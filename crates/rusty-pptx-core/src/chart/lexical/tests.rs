//! Expected values are pasted from python-pptx 1.0.2 probes (plan T26c §2: the `value(..)` and
//! `ptCount_val(..)` lines).

use super::*;

fn float(text: &str) -> std::result::Result<f64, String> {
    match Lexical::new(Some(text), NumKind::Float).to_num() {
        Ok(Num::Float(f)) => Ok(f),
        Ok(other) => panic!("{other:?}"),
        Err(e) => Err(format!("{}: {e}", err_class(&e))),
    }
}

fn int(text: &str) -> std::result::Result<String, String> {
    match Lexical::new(Some(text), NumKind::Int).to_num() {
        Ok(Num::Int(i)) => Ok(i.digits_unchecked()),
        Ok(other) => panic!("{other:?}"),
        Err(e) => Err(format!("{}: {e}", err_class(&e))),
    }
}

fn err_class(e: &Error) -> &'static str {
    match e {
        Error::Value(_) => "ValueError",
        Error::Type(_) => "TypeError",
        other => panic!("{other:?}"),
    }
}

#[test]
fn value_lines_of_the_probe() {
    assert_eq!(float(" 1.5 "), Ok(1.5));
    assert_eq!(float("1_0"), Ok(10.0));
    assert!(float("nan").unwrap().is_nan());
    assert_eq!(float("1e400"), Ok(f64::INFINITY));
    assert_eq!(float("\u{661}"), Ok(1.0));
    assert_eq!(
        float("abc"),
        Err("ValueError: could not convert string to float: 'abc'".into())
    );
    assert_eq!(
        float(""),
        Err("ValueError: could not convert string to float: ''".into())
    );
    assert_eq!(
        Lexical::new(None, NumKind::Float)
            .to_num()
            .unwrap_err()
            .to_string(),
        "float() argument must be a string or a real number, not 'NoneType'"
    );
}

#[test]
fn pt_count_lines_of_the_probe() {
    assert_eq!(int(" 3 "), Ok("3".into()));
    assert_eq!(int("-1"), Ok("-1".into()));
    assert_eq!(
        int("99999999999999999999999"),
        Ok("99999999999999999999999".into())
    );
    assert_eq!(
        int("3.0"),
        Err("ValueError: invalid literal for int() with base 10: '3.0'".into())
    );
    assert_eq!(
        int("0x3"),
        Err("ValueError: invalid literal for int() with base 10: '0x3'".into())
    );
    assert_eq!(
        Lexical::new(None, NumKind::Int)
            .to_num()
            .unwrap_err()
            .to_string(),
        "int() argument must be a string, a bytes-like object or a real number, not 'NoneType'"
    );
}

fn plain(text: &str, kind: NumKind) -> Option<Num> {
    Lexical::new(Some(text), kind).plain()
}

#[test]
fn plain_is_some_only_for_plain_literals() {
    let f = |t: &str| plain(t, NumKind::Float);
    assert_eq!(f("1.5"), Some(Num::Float(1.5)));
    assert_eq!(f("+1"), Some(Num::Float(1.0)));
    assert_eq!(f("1e308"), Some(Num::Float(1e308)));
    assert_eq!(f("1e309"), None);
    assert!(matches!(f("-0.0"), Some(Num::Float(z)) if z.to_bits() == (-0.0f64).to_bits()));
    for not_plain in [
        " 1.5 ", "1_0", "nan", "1e400", "\u{661}", "", "1.", ".5", "1e", "0x1", "inf", "--1",
    ] {
        assert_eq!(f(not_plain), None, "{not_plain:?}");
    }
    assert_eq!(Lexical::new(None, NumKind::Float).plain(), None);
}

#[test]
fn plain_int_stays_within_i64() {
    let i = |t: &str| plain(t, NumKind::Int);
    assert_eq!(
        i("9223372036854775807"),
        Some(Num::Int(PyInt::Small(i64::MAX.into())))
    );
    assert_eq!(i("9223372036854775808"), None);
    assert_eq!(
        i("-9223372036854775808"),
        Some(Num::Int(PyInt::Small(i64::MIN.into())))
    );
    assert_eq!(i("+7"), Some(Num::Int(PyInt::Small(7))));
    assert_eq!(i("3.0"), None);
    assert_eq!(i("1e3"), None);
}

#[test]
fn plain_length_boundary_is_32_bytes() {
    let at = "1".repeat(32);
    let over = "1".repeat(33);
    assert!(plain(&at, NumKind::Float).is_some());
    assert_eq!(plain(&over, NumKind::Float), None);
}

struct Xorshift(u64);

impl Xorshift {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }

    fn digits(&mut self, max: u64) -> String {
        let n = 1 + self.next() % max;
        (0..n)
            .map(|_| char::from(b'0' + (self.next() % 10) as u8))
            .collect()
    }
}

#[test]
fn plain_equals_to_num_bit_for_bit_on_10000_literals() {
    let mut r = Xorshift(0x9e37_79b9_7f4a_7c15);
    let mut plain_seen = 0;
    for _ in 0..10_000 {
        let mut s = String::new();
        match r.next() % 3 {
            0 => s.push('+'),
            1 => s.push('-'),
            _ => {}
        }
        s += &r.digits(14);
        if r.next().is_multiple_of(2) {
            s += ".";
            s += &r.digits(14);
        }
        if r.next().is_multiple_of(3) {
            s += if r.next().is_multiple_of(2) { "e" } else { "E" };
            match r.next() % 3 {
                0 => s.push('+'),
                1 => s.push('-'),
                _ => {}
            }
            s += &r.digits(3);
        }
        for kind in [NumKind::Int, NumKind::Float] {
            let lx = Lexical::new(Some(&s), kind);
            if let Some(p) = lx.plain() {
                plain_seen += 1;
                match (p, lx.to_num().unwrap()) {
                    (Num::Float(a), Num::Float(b)) => assert_eq!(a.to_bits(), b.to_bits(), "{s}"),
                    (a, b) => assert_eq!(a, b, "{s}"),
                }
            }
        }
    }
    assert!(plain_seen > 5_000, "{plain_seen}");
}
