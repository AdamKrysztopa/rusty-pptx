# Divergence register

This register lists every intentional or unavoidable difference between rusty_pptx and python-pptx 1.0.2.
Each entry names the test that pins the difference and remains open until that test passes.

## DIV-001: class signatures on Python 3.9

- Behaviour: On CPython 3.9, `inspect.signature()` fails for natively implemented rusty_pptx classes. Method and function signatures are unaffected. PyO3 exposes class signatures through `__text_signature__`, which CPython reads for classes only starting with 3.10.
- Scope: Python 3.9 only. 3.10 and later match the ledger.
- Test: pending (owner T30) `tests/test_surface.py::test_class_signatures_match_ledger`, which checks every class signature on 3.10+ and records the 3.9 skip.

## DIV-002: fit_text with Pillow's RAQM layout

- Behaviour: `TextFrame.fit_text()` implements the BASIC layout profile (Skrifa hinted metrics with kerning). When Pillow uses RAQM layout (libraqm and FriBiDi found at runtime), python-pptx can choose a different size. For `"AV AV"` in the 47 x 15 box from probe P4, BASIC gives 17 pt and RAQM gives 18 pt.
- Scope: Oracle environments where Pillow has RAQM available.
- Test: pending (owner T22) `scn_fit_text_boundaries`, RAQM diagnostic lane.

## DIV-003: identity of third-party exceptions

- Behaviour: When python-pptx propagates an lxml or Pillow exception (`lxml.etree.XMLSyntaxError`, `PIL.UnidentifiedImageError`), rusty_pptx raises a class with the same name and builtin bases (`SyntaxError`, `OSError`). This class does not derive from `PythonPptxError`. It is not the lxml or Pillow class: `except lxml.etree.XMLSyntaxError` does not catch it, while `except SyntaxError` and `except OSError` do.
- Scope: Code that catches lxml or Pillow exception classes by identity.
- Test: `tests/test_errors.py::test_every_variant_maps`

## DIV-004: image parity is judged on Python 3.13

- Behaviour: Pillow 13 requires Python 3.11 or later, so the oracle on Python 3.9 and 3.10 runs an older version of Pillow. Expected image and font values come from Pillow 13.0.0 on CPython 3.13. Parity is judged in that environment.
- Scope: Oracle runs on Python versions earlier than 3.11.
- Test: pending (owner T20) `scn_add_picture_each_format_and_size_combo`, expected values from `scripts/gen_image_expected.py` on 3.13.

## DIV-005: buffer limit for very long attribute values

- Behaviour: libxml2 2.14.6 inside lxml 6.1.3, with python-pptx parser settings and `huge_tree` off, rejects some attribute values just under 10,000,000 bytes with "Resource limit exceeded: Buffer size limit exceeded, try XML_PARSE_HUGE". This depends on libxml2's input buffering: the parser's distance from the start of its buffer and from the end of the input, not only the value's length. A measured single 9,999,999-byte attribute value in a one-element document is rejected by lxml. rusty_pptx rejects attribute values of 10,000,000 bytes or more with the same message and accepts shorter values.
- Scope: XML parts with a single attribute value close to 10 MB. Text nodes, comments, names and nesting depth use the same limits as libxml2 and are tested to agree.
- Test: `tests/xml/test_conformance.py::test_divergence_attribute_buffer_limit`

## DIV-006: encodings without a native decoder

- Behaviour: rusty_pptx accepts exactly the encoding labels accepted by lxml 6.1.3. `scripts/gen_charsets.py` generates the label list and decoding data from lxml. Single-byte charsets use byte tables probed from lxml. Japanese, Chinese and Korean multi-byte charsets (Shift_JIS, CP932, EUC-JP, ISO-2022-JP, EUC-KR, CP949, GB2312, GBK, GB18030, Big5, CP950, Big5-HKSCS and their aliases) use `encoding_rs` corrected by exception tables probed from lxml. The byte stream is split as iconv splits it, using prefixes probed from lxml at the end of a document to determine whether iconv holds a prefix as incomplete, rejects it or decodes it. Probes cover every resulting one- to three-byte sequence and every four-byte GB18030 sequence ending in `0x30`–`0x39`; other four-byte sequences are sampled (all last-byte values for one prefix in 64, five edge values for the rest), and the generator fails if any sampled sequence disagrees with `encoding_rs`. All of these agree with iconv byte for byte. The remaining 41 labels are decoded by lxml through iconv but have no decoder in rusty_pptx. A part declaring one fails with "Unsupported encoding: NAME". These labels are UTF-7, ISO-2022-JP-1, ISO-2022-JP-2, ISO-2022-KR, ISO-2022-CN, ISO-2022-CN-EXT, HZ, EUC-TW, JOHAB (CP1361), CP50221, C99 and JAVA, the raw 94x94 sets KSC_5601, GB_2312-80, JIS_X0208 and ISO-IR-165, and their aliases.
- Scope: XML parts that declare one of these 41 encodings. PowerPoint writes UTF-8.
- Test: `tests/xml/test_conformance.py::test_divergence_charsets_without_decoder`

## DIV-007: invalid UTF-8 that libxml2 never decodes

- Behaviour: rusty_pptx validates the whole UTF-8 input before parsing. It rejects invalid UTF-8 bytes wherever they occur with "Invalid bytes in character encoding". libxml2 decodes UTF-8 only as it reads. In an entity value, it stops expanding at a reference to an undeclared parameter entity and never decodes the rest of the value. lxml accepts `<!DOCTYPE a [<!ENTITY e '%p1;\xcd'>]><a/>`, with byte 0xCD after the reference. rusty_pptx rejects it. The same holds for a parameter-entity declaration. Both reject invalid bytes earlier in an entity value with the same message. rusty_pptx reports the column of the first invalid byte. lxml reports the same line with a column 0 to 8 further in the measured cases. Both report column 26 for `'\xc1'` and column 27 for `'x\xff'`. For `'x\xe4\xb8'`, lxml reports column 28 and rusty_pptx reports column 27. For the value `中` followed by bytes `F8 88 80 80`, lxml reports column 32 and rusty_pptx reports column 27. When a line break follows the invalid bytes inside the value, lxml reports the next line. Invalid bytes after the root element already match lxml: neither reads them after an earlier error; otherwise, both report trailing content.
- Scope: Documents with an internal DTD subset whose entity values contain invalid UTF-8. PowerPoint writes valid UTF-8 and no DTD.
- Test: `tests/xml/test_conformance.py::test_divergence_undecoded_bytes_in_entity_values` and `tests/xml/test_conformance.py::test_divergence_columns_of_invalid_bytes_in_entity_values`
- Status: approved by owner 2026-11-19; corrected column range re-confirmed by owner 2026-11-19.

## DIV-008: position and message of encoding errors found late in a converted document

- Behaviour: libxml2 reads non-UTF-8 input in 4000-byte pieces. It converts the next piece when the parser comes within 250 converted characters of the converted end. Invalid sequences in the first piece fail at the encoding switch. Invalid sequences in later pieces are reported only if the parser gets that far. rusty_pptx models this behaviour. Accept/reject decisions and exception classes agree in every measured case. The author's run covered 476,381 randomly generated documents of 3,000-13,000 bytes in about 11 distinct encodings, tested against lxml 6.1.3 / libxml2 2.14.6. There were no accept/reject differences. Reported lines and columns agree in about 98.5% of those documents. The median column difference is 1 and the largest measured difference is 249. Differences exceed 8 columns in about 0.12% of documents. libxml2 converts at its first internal read point inside the window. rusty_pptx models these points for text, comments, CDATA, processing instructions, attribute values and tags, but not for every construct. For BIG5 input containing `<r>`, 1000 `<a/>` tags and bytes `0x81 0x20`, lxml reports column 3753 and rusty_pptx reports column 3752. Both report "Invalid bytes in character encoding". Lines differ in 2 of 300,000 documents in the reviewer's run. For one BIG5 document, lxml reports line 105 column 2360 and rusty_pptx reports line 129 column 5. For one UTF-16LE document, lxml reports line 1 column 1791 and rusty_pptx reports line 23 column 5. Messages differ in 37 documents in the author's run. When two errors arise at the point where more input is converted, either implementation can report a different error first. An "Attribute ... redefined" or undeclared namespace prefix error can appear instead of "Invalid bytes in character encoding". For BIG5 input containing `<r>`, 3701 blanks, `<e>&undef;</e>`, 300 blanks and bytes `0x81 0x20`, lxml reports "Entity 'undef' not defined" and rusty_pptx reports "Invalid bytes in character encoding". Both report column 3752.
- Scope: Non-UTF-8 XML parts larger than 4000 bytes that contain invalid byte sequences. Accept/reject decisions and exception classes agree with lxml; the reported column, line or message can differ. PowerPoint writes UTF-8.
- Test: `tests/xml/test_conversion_pieces.py::test_divergence_position_of_late_conversion_errors`
- Status: approved by owner 2026-11-19.

## DIV-011: slice assignment of an ancestor

- Behaviour: In lxml, `element[slice] = elements` checks for a cycle only when it reaches an assigned element that is `element` itself or one of its ancestors. When the operation appends because the slice runs to the end of the children, for example `a[1:] = [r]` on `<r><a><b/><c/></a></r>`, lxml has already removed the slice's old children before raising ValueError("cannot append parent to itself"). The tree is left as `<r><a><b/></a></r>`. When the operation inserts before an existing child, for example `a[0:1] = [r]`, lxml performs no check and links a cycle, corrupting its tree. rusty_pptx checks every assigned element before changing anything and raises the same ValueError with the same message; the tree is unchanged.
- Scope: Slice assignment whose sequence contains the target element or an ancestor of it.
- Test: `tests/xml/test_tree_differential.py::test_divergence_slice_assignment_of_ancestor` and `cargo:rusty-pptx-core::xml::tree_tests::replace_slice_rejects_ancestor_before_touching_tree`

## DIV-012: item assignment of an ancestor or of the element itself

- Behaviour: In lxml, `parent[i] = node` performs no cycle check: if `node` is `parent` or an ancestor of it, lxml links a cycle. If `node` is already `parent[i]`, lxml frees the node's tail text and then reads it (a use-after-free). rusty_pptx raises ValueError("cannot append parent to itself") for an ancestor, before changing anything. When `node` is already `parent[i]`, it removes the node's tail, which is what lxml removes before the freed memory is read, and changes nothing else.
- Scope: `element[index] = value` with `value` being the element, an ancestor of it, or the child already at that index.
- Test: `tests/xml/test_tree_differential.py::test_divergence_item_assignment_of_ancestor_or_self`

## DIV-013: a parsed root moved to another document

- Behaviour: lxml moves a document's root element into another document when it is appended or inserted there, for example when appending one part's root element into another part's tree. Upstream, the source part keeps its `_element` pointer to that element, which now lives in the other part, and serializes it from there. rusty_pptx keeps one tree per part and refuses to move a subtree that contains another document's parsed root element: it raises ValueError("cannot move a document's root element into another document") and neither document changes. Moving the root within its own document is allowed and matches lxml.
- Scope: Moving a part's root element (or an element containing it) into another part. python-pptx's own API never does this.
- Test: `tests/xml/test_tree_differential.py::test_divergence_root_moved_to_another_document`

## DIV-014: entity references moved to another document

- Behaviour: Parts are parsed with `resolve_entities=False`, so references to internal entities stay in the tree, as nodes or inside attribute values. When lxml moves such a reference into another document, the reference keeps pointing at the entity declaration in the source document's DTD. Once the source document is freed, this is a use-after-free (reproduced under macOS Guard Malloc), and the destination part has no declaration for the entity. rusty_pptx refuses the move: moving a subtree containing an entity reference node, or an attribute value holding an entity reference, into another document raises ValueError("cannot move entity references into another document"), and neither document changes. Moves within one document are unaffected.
- Scope: Parts whose XML declares internal entities in a DTD, which PowerPoint does not write.
- Test: `tests/xml/test_tree_differential.py::test_divergence_entity_reference_moved_to_another_document` and `cargo:rusty-pptx-core::xml::tree_tests::cross_document_entity_moves_refused`

## DIV-030: corrupt WEBP, AVIF and ICO files are classified approximately

- Behaviour: The Rust image probe follows Pillow 13.0.0's plugin registry in Pillow's order, but approximates three formats whose opening depends on decoders. WEBP uses a port of libwebp's demuxer, AVIF uses an ISO BMFF box walk and the primary `ispe` size, and ICO uses the directory and embedded PNG or DIB header. Valid files, including those followed by trailing bytes, are recognised with the correct format and size; python-pptx rejects them with `ValueError` from `ext` either way. For damaged files, the exception class or whether opening succeeds can differ from Pillow. Seeded mutants of one sample per format differed for roughly 12–19 percent of ICO files, 10 percent of AVIF files and under 1 percent of WEBP files. Six damaged files in `tests/corpus/image_divergences.json` pin the probe's current answers; the test fails if any answer changes.
- Scope: Damaged or crafted WEBP, AVIF and ICO files only. python-pptx cannot store these formats, so no valid input changes outcome.
- Test: `cargo:rusty-pptx-core::image::tests::div_030_decoder_backed_formats_are_approximate`

## DIV-031: fractional IM image sizes are truncated

- Behaviour: Pillow's IM plugin accepts a header such as `Image size (x*y): 3.5*2` and reports the size as `(3.5, 2)`. The Rust image probe reports whole pixels, truncating toward zero with a minimum of 1 for positive fractions, so a size of 0.5 by 2 is still recognised. The test opens the committed IM sample with a fractional size, checks the truncated size and checks that `ext` still raises `ValueError`.
- Scope: Code that reads the size of IM files with fractional dimensions. No other format reports fractional sizes, and python-pptx cannot store IM files.
- Test: `cargo:rusty-pptx-core::image::tests::div_031_im_fractional_size_is_truncated`

## DIV-041: interpreter arithmetic width on Windows

- Behaviour: FreeType stores interpreter stack values and some fixed-point intermediates, including the IUP scale from `FT_DivFix`, in `FT_Long`. rusty_pptx uses the same platform width: 64 bits on macOS and Linux, 32 bits on Windows, where Pillow's wheels use MSVC. On macOS, outcomes match Pillow for `m01057_prep_Carlito-BoldItalic`, whose MUL produces 15,542,318,080, and `m02723_fpgm_NotoSans-Regular`, whose IUP scale leaves the 32-bit range. Windows expectations are rusty_pptx's own 32-bit results, stored as `ft_long_32` in `tests/corpus/font_mutants_expected.json`. They have not been compared with Pillow on Windows and remain unverified.
- Scope: Windows only. Damaged bytecode whose arithmetic leaves the 32-bit range: 2 of the 8,000 damaged fonts. No valid test font is affected.
- Test: `cargo:rusty-pptx-core::damaged_bytecode_matches_pillow`

## DIV-047: interpreter coordinates beyond 32 bits

- Behaviour: rusty_pptx previously stored control value table entries, storage area entries and zone coordinates in 32 bits. Control value table and storage area entries now follow FreeType's `FT_Long` width: 64 bits on macOS and Linux, 32 bits on Windows. The earlier mutant `r3_wide_cvt_storage_fpgm_NotoSans-Regular` now matches Pillow and is a must-match mutant of `damaged_bytecode_matches_pillow`. Zone point coordinates and the distances computed from them remain 32-bit, using the vendored skrifa interpreter's `F26Dot6`, while FreeType's `FT_F26Dot6` and `FT_Pos` are `FT_Long`. A damaged font program that moves a point by a value beyond 32 bits, producing a coordinate beyond about 33.5 million pixels, gives FreeType a bounding box that rusty_pptx cannot represent. Pillow then narrows that 64-bit box to a C int. For Carlito-Italic with two `fpgm` byte edits (offsets 18448 -> 127 and 17564 -> 128), at 1 ppem with the first corpus text, Pillow's top is -134701924 and rusty_pptx's is -19565822.
- Scope: Found on 4 of 11,400 fonts with damaged `fpgm`, `prep` or glyph programs in one 60-second random run over those tables (seed 42); none of 9,100 fonts with damaged `fpgm`, `prep`, `cvt` or `maxp` in another run (seed 41), and none of 7,900 fonts with any damaged table (seed 31). One more of 8,000 fonts with any damaged table (seed 2026112002) shows it. The five are the mutants `t22c_wide_coordinates_*` in `tests/corpus/font_tables_pending.json`. No valid test font is affected: all 13 fonts match at sizes 1 to 72. Windows is expected to match on these because `FT_Long` is 32 bits there, but this is unverified.
- Status: pending; owner unassigned, to be decided by the project owner. The test pins rusty_pptx's current outcome and fails if it changes or starts matching Pillow.
- Test: `cargo:rusty-pptx-core::wide_interpreter_values_pending`
