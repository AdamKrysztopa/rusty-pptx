//! Fixture for tests/test_check_task.py: one passing test and one that is listed but never runs.

#[cfg(test)]
mod cases {
    #[test]
    fn passes() {}

    #[test]
    #[ignore = "listed by --list but never run by --exact"]
    fn ignored_one() {}

    #[test]
    fn fails() {
        panic!("fixture failure");
    }
}
