//! One line per glyph, as `tools/autohint/ftdump.c` prints it for FreeType: the advance and
//! the control box in 26.6 after the automatic hinter, for comparing glyph by glyph.
//!
//! Usage: `cargo run --release --features test-hooks --example autohint_dump -- <font> <ppem> [gid]`
//! With a glyph index it prints the points the pen receives, in 26.6.

use rusty_pptx_core::fonts::Font;

fn main() {
    let mut args = std::env::args().skip(1);
    let path = args.next().expect("usage: autohint_dump <font> <ppem>");
    let ppem: u32 = args.next().expect("ppem").parse().expect("ppem");
    let only: Option<u32> = args.next().map(|g| g.parse().expect("gid"));
    let font = Font::open(path.as_ref()).expect("open");
    let sized = font.at_size(ppem).expect("size");
    if let Some(gid) = only {
        for (x, y) in sized.debug_points(gid).expect("points") {
            println!("{x} {y}");
        }
        return;
    }
    for gid in 0u32.. {
        match sized.debug_glyph(gid) {
            Ok((advance, [x0, y0, x1, y1])) => println!("{gid} {advance} {x0} {y0} {x1} {y1}"),
            Err(e) if e.to_string() == "invalid argument" => break,
            Err(_) => println!("{gid} err"),
        }
    }
}
