//! Plant the release of a stream owner's last reference inside detached native loading.

use pyo3::Python;
use rusty_pptx_core::opc::Blob;

use crate::streams::AttachedStreamOwners;

pub fn release_while_detached(py: Python<'_>, members: &[(String, Blob)]) {
    let owners = AttachedStreamOwners::new(py, members);
    py.detach(move || drop(owners));
}
