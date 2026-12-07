//! libxml2's `timsort.h` (the sort behind `xmlXPathNodeSetSort`), step for step. Its comparator
//! answers -2 for nodes of different trees, which is not a total order, so the result depends
//! on exactly which pairs the algorithm compares and in what order.

fn compute_minrun(size: usize) -> usize {
    let top_bit = 64 - (size as u64).leading_zeros() as usize;
    let shift = top_bit.max(6) - 6;
    let minrun = size >> shift;
    let mask = (1usize << shift) - 1;
    if mask & size != 0 { minrun + 1 } else { minrun }
}

fn binary_insertion_find<T: Copy>(
    dst: &[T],
    x: T,
    size: usize,
    cmp: &mut impl FnMut(T, T) -> i32,
) -> usize {
    let mut l = 0;
    let mut r = size - 1;
    let mut c = r >> 1;
    if cmp(x, dst[0]) < 0 {
        return 0;
    } else if cmp(x, dst[r]) > 0 {
        return r;
    }
    let mut cx = dst[c];
    loop {
        let val = cmp(x, cx);
        if val < 0 {
            if c - l <= 1 {
                return c;
            }
            r = c;
        } else {
            if r - c <= 1 {
                return c + 1;
            }
            l = c;
        }
        c = l + ((r - l) >> 1);
        cx = dst[c];
    }
}

fn binary_insertion_sort_start<T: Copy>(
    dst: &mut [T],
    start: usize,
    size: usize,
    cmp: &mut impl FnMut(T, T) -> i32,
) {
    for i in start..size {
        if cmp(dst[i - 1], dst[i]) <= 0 {
            continue;
        }
        let x = dst[i];
        let location = binary_insertion_find(dst, x, i, cmp);
        let mut j = i - 1;
        loop {
            if j < location {
                break;
            }
            dst[j + 1] = dst[j];
            if j == 0 {
                break;
            }
            j -= 1;
        }
        dst[location] = x;
    }
}

fn count_run<T: Copy>(
    dst: &mut [T],
    start: usize,
    size: usize,
    cmp: &mut impl FnMut(T, T) -> i32,
) -> usize {
    if size - start == 1 {
        return 1;
    }
    if start >= size - 2 {
        if cmp(dst[size - 2], dst[size - 1]) > 0 {
            dst.swap(size - 2, size - 1);
        }
        return 2;
    }
    let mut curr = start + 2;
    if cmp(dst[start], dst[start + 1]) <= 0 {
        loop {
            if curr == size - 1 {
                break;
            }
            if cmp(dst[curr - 1], dst[curr]) > 0 {
                break;
            }
            curr += 1;
        }
        curr - start
    } else {
        loop {
            if curr == size - 1 {
                break;
            }
            if cmp(dst[curr - 1], dst[curr]) <= 0 {
                break;
            }
            curr += 1;
        }
        dst[start..curr].reverse();
        curr - start
    }
}

#[derive(Clone, Copy, Default)]
struct Run {
    start: usize,
    length: usize,
}

fn check_invariant(stack: &[Run], n: usize) -> bool {
    if n < 2 {
        return true;
    }
    if n == 2 {
        return stack[0].length > stack[1].length;
    }
    let (a, b, c) = (
        stack[n - 3].length,
        stack[n - 2].length,
        stack[n - 1].length,
    );
    !(a <= b + c || b <= c)
}

fn merge<T: Copy>(dst: &mut [T], stack: &[Run], n: usize, cmp: &mut impl FnMut(T, T) -> i32) {
    let a = stack[n - 2].length;
    let b = stack[n - 1].length;
    let curr = stack[n - 2].start;
    if a < b {
        let storage: Vec<T> = dst[curr..curr + a].to_vec();
        let (mut i, mut j) = (0, curr + a);
        for k in curr..curr + a + b {
            if i < a && j < curr + a + b {
                if cmp(storage[i], dst[j]) <= 0 {
                    dst[k] = storage[i];
                    i += 1;
                } else {
                    dst[k] = dst[j];
                    j += 1;
                }
            } else if i < a {
                dst[k] = storage[i];
                i += 1;
            } else {
                break;
            }
        }
    } else {
        let storage: Vec<T> = dst[curr + a..curr + a + b].to_vec();
        let (mut i, mut j, mut k) = (b, curr + a, curr + a + b);
        while k > curr {
            k -= 1;
            if i > 0 && j > curr {
                if cmp(dst[j - 1], storage[i - 1]) > 0 {
                    j -= 1;
                    dst[k] = dst[j];
                } else {
                    i -= 1;
                    dst[k] = storage[i];
                }
            } else if i > 0 {
                i -= 1;
                dst[k] = storage[i];
            } else {
                break;
            }
        }
    }
}

fn collapse<T: Copy>(
    dst: &mut [T],
    stack: &mut [Run],
    mut n: usize,
    size: usize,
    cmp: &mut impl FnMut(T, T) -> i32,
) -> usize {
    loop {
        if n <= 1 {
            break;
        }
        if n == 2
            && (stack[0].length + stack[1].length == size || stack[0].length <= stack[1].length)
        {
            merge(dst, stack, n, cmp);
            stack[0].length += stack[1].length;
            n -= 1;
            break;
        } else if n == 2 {
            break;
        }
        let (b, c, d) = (
            stack[n - 3].length,
            stack[n - 2].length,
            stack[n - 1].length,
        );
        let abc = n >= 4 && stack[n - 4].length <= b + c;
        let bcd = b <= c + d || abc;
        let cd = c <= d;
        if !bcd && !cd {
            break;
        }
        if bcd && !cd {
            merge(dst, stack, n - 1, cmp);
            stack[n - 3].length += stack[n - 2].length;
            stack[n - 2] = stack[n - 1];
            n -= 1;
        } else {
            merge(dst, stack, n, cmp);
            stack[n - 2].length += stack[n - 1].length;
            n -= 1;
        }
    }
    n
}

/// `PUSH_NEXT`; false once the whole array is sorted.
fn push_next<T: Copy>(
    dst: &mut [T],
    size: usize,
    minrun: usize,
    stack: &mut [Run],
    n: &mut usize,
    curr: &mut usize,
    cmp: &mut impl FnMut(T, T) -> i32,
) -> bool {
    let mut len = count_run(dst, *curr, size, cmp);
    let run = minrun.min(size - *curr);
    if run > len {
        binary_insertion_sort_start(&mut dst[*curr..], len, run, cmp);
        len = run;
    }
    stack[*n] = Run {
        start: *curr,
        length: len,
    };
    *n += 1;
    *curr += len;
    if *curr == size {
        while *n > 1 {
            merge(dst, stack, *n, cmp);
            stack[*n - 2].length += stack[*n - 1].length;
            *n -= 1;
        }
        return false;
    }
    true
}

pub(super) fn tim_sort<T: Copy>(dst: &mut [T], mut cmp: impl FnMut(T, T) -> i32) {
    let size = dst.len();
    if size <= 1 {
        return;
    }
    if size < 64 {
        binary_insertion_sort_start(dst, 1, size, &mut cmp);
        return;
    }
    let minrun = compute_minrun(size);
    let mut stack = [Run::default(); 128];
    let (mut n, mut curr) = (0usize, 0usize);
    for _ in 0..3 {
        if !push_next(dst, size, minrun, &mut stack, &mut n, &mut curr, &mut cmp) {
            return;
        }
    }
    loop {
        if !check_invariant(&stack, n) {
            n = collapse(dst, &mut stack, n, size, &mut cmp);
            continue;
        }
        if !push_next(dst, size, minrun, &mut stack, &mut n, &mut curr, &mut cmp) {
            return;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::tim_sort;

    #[test]
    fn sorts_like_a_stable_sort_under_a_total_order() {
        let mut seed = 7u64;
        for len in [0usize, 1, 2, 5, 63, 64, 65, 200, 1000, 5000] {
            let mut v: Vec<u32> = (0..len)
                .map(|_| {
                    seed = seed
                        .wrapping_mul(6364136223846793005)
                        .wrapping_add(1442695040888963407);
                    (seed >> 40) as u32 % 50
                })
                .collect();
            let mut want = v.clone();
            want.sort();
            tim_sort(&mut v, |a, b| (a as i64 - b as i64).signum() as i32);
            assert_eq!(v, want, "len {len}");
        }
    }
}
