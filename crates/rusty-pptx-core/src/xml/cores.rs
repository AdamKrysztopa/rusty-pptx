//! The number of performance cores, where the platform tells them apart from the rest.

#[cfg(target_os = "macos")]
pub(super) fn performance_cores() -> Option<usize> {
    unsafe extern "C" {
        fn sysctlbyname(
            name: *const std::ffi::c_char,
            old: *mut std::ffi::c_void,
            old_len: *mut usize,
            new: *mut std::ffi::c_void,
            new_len: usize,
        ) -> std::ffi::c_int;
    }
    let mut n: i32 = 0;
    let mut len = size_of::<i32>();
    // SAFETY: the name is NUL-terminated, `old` and `len` describe `n`, and nothing is set.
    let rc = unsafe {
        sysctlbyname(
            c"hw.perflevel0.physicalcpu".as_ptr(),
            (&raw mut n).cast(),
            &mut len,
            std::ptr::null_mut(),
            0,
        )
    };
    (rc == 0 && len == size_of::<i32>())
        .then_some(n)
        .and_then(|n| usize::try_from(n).ok())
}

#[cfg(not(target_os = "macos"))]
pub(super) fn performance_cores() -> Option<usize> {
    None
}
