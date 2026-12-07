# Divergence register

<!-- Generated from contracts/divergences/ by scripts/gen_divergences.py. Edit the DIV files. -->

This register lists every intentional or unavoidable difference between rusty_pptx and python-pptx 1.0.2.
Each entry names the test that pins the difference and remains open until that test passes.

## DIV-002: fit_text with Pillow's RAQM layout

- Behaviour: `TextFrame.fit_text()` implements the BASIC layout profile (Skrifa hinted metrics with kerning). When Pillow uses RAQM layout (libraqm and FriBiDi found at runtime), python-pptx can choose a different size. For `"AV AV"` in the 47 x 15 box from probe P4, BASIC gives 17 pt and RAQM gives 18 pt.
- Scope: Oracle environments where Pillow has RAQM available.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T22.
- Test: `tests/test_t22g_raqm.py::test_raqm_layout_fits_av_av_one_point_larger`
- Status: approved by owner 2026-11-26.

## DIV-004: image parity is judged on Python 3.13

- Behaviour: Pillow 13 requires Python 3.11 or later, so the oracle on Python 3.9 and 3.10 runs an older version of Pillow. Expected image and font values come from Pillow 13.0.0 on CPython 3.13. Parity is judged in that environment.
- Scope: Oracle runs on Python versions earlier than 3.11.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T20.
- Test: `tests/oracle/scenarios/test_shapes_picture.py::scn_add_picture_each_format_and_size_combo`
- Status: approved by owner 2026-11-27.

## DIV-005: buffer limit for very long attribute values

- Behaviour: libxml2 2.14.6 inside lxml 6.1.3, with python-pptx parser settings and `huge_tree` off, rejects some attribute values just under 10,000,000 bytes with "Resource limit exceeded: Buffer size limit exceeded, try XML_PARSE_HUGE". This depends on libxml2's input buffering: the parser's distance from the start of its buffer and from the end of the input, not only the value's length. A measured single 9,999,999-byte attribute value in a one-element document is rejected by lxml. rusty_pptx rejects attribute values of 10,000,000 bytes or more with the same message and accepts shorter values.
- Scope: XML parts with a single attribute value close to 10 MB. Text nodes, comments, names and nesting depth use the same limits as libxml2 and are tested to agree.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T09.
- Test: `tests/xml/test_conformance.py::test_divergence_attribute_buffer_limit`
- Status: approved by owner 2026-11-27.

## DIV-007: invalid UTF-8 that libxml2 never decodes

- Behaviour: rusty_pptx validates the whole UTF-8 input before parsing. It rejects invalid UTF-8 bytes wherever they occur with "Invalid bytes in character encoding". libxml2 decodes UTF-8 only as it reads. In an entity value, it stops expanding at a reference to an undeclared parameter entity and never decodes the rest of the value. lxml accepts `<!DOCTYPE a [<!ENTITY e '%p1;\xcd'>]><a/>`, with byte 0xCD after the reference. rusty_pptx rejects it. The same holds for a parameter-entity declaration. Both reject invalid bytes earlier in an entity value with the same message. rusty_pptx reports the column of the first invalid byte. lxml reports the same line with a column 0 to 8 further in the measured cases. Both report column 26 for `'\xc1'` and column 27 for `'x\xff'`. For `'x\xe4\xb8'`, lxml reports column 28 and rusty_pptx reports column 27. For the value `中` followed by bytes `F8 88 80 80`, lxml reports column 32 and rusty_pptx reports column 27. When a line break follows the invalid bytes inside the value, lxml reports the next line. Invalid bytes after the root element already match lxml: neither reads them after an earlier error; otherwise, both report trailing content.
- Scope: Documents with an internal DTD subset whose entity values contain invalid UTF-8. PowerPoint writes valid UTF-8 and no DTD.
- Input class: 2, synthetic corruption.
- Owner task: T09.
- Test: `tests/xml/test_conformance.py::test_divergence_undecoded_bytes_in_entity_values` and `tests/xml/test_conformance.py::test_divergence_columns_of_invalid_bytes_in_entity_values`
- Status: approved by owner 2026-11-19; corrected column range re-confirmed by owner 2026-11-19.

## DIV-008: position and message of encoding errors found late in a converted document

- Behaviour: libxml2 reads non-UTF-8 input in 4000-byte pieces. It converts the next piece when the parser comes within 250 converted characters of the converted end. Invalid sequences in the first piece fail at the encoding switch. Invalid sequences in later pieces are reported only if the parser gets that far. rusty_pptx models this behaviour. Accept/reject decisions and exception classes agree in every measured case. The author's run covered 476,381 randomly generated documents of 3,000-13,000 bytes in about 11 distinct encodings, tested against lxml 6.1.3 / libxml2 2.14.6. There were no accept/reject differences. Reported lines and columns agree in about 98.5% of those documents. The median column difference is 1 and the largest measured difference is 249. Differences exceed 8 columns in about 0.12% of documents. libxml2 converts at its first internal read point inside the window. rusty_pptx models these points for text, comments, CDATA, processing instructions, attribute values and tags, but not for every construct. For BIG5 input containing `<r>`, 1000 `<a/>` tags and bytes `0x81 0x20`, lxml reports column 3753 and rusty_pptx reports column 3752. Both report "Invalid bytes in character encoding". Lines differ in 2 of 300,000 documents in the reviewer's run. For one BIG5 document, lxml reports line 105 column 2360 and rusty_pptx reports line 129 column 5. For one UTF-16LE document, lxml reports line 1 column 1791 and rusty_pptx reports line 23 column 5. Messages differ in 37 documents in the author's run. When two errors arise at the point where more input is converted, either implementation can report a different error first. An "Attribute ... redefined" or undeclared namespace prefix error can appear instead of "Invalid bytes in character encoding". For BIG5 input containing `<r>`, 3701 blanks, `<e>&undef;</e>`, 300 blanks and bytes `0x81 0x20`, lxml reports "Entity 'undef' not defined" and rusty_pptx reports "Invalid bytes in character encoding". Both report column 3752.
- Scope: Non-UTF-8 XML parts larger than 4000 bytes that contain invalid byte sequences. Accept/reject decisions and exception classes agree with lxml; the reported column, line or message can differ. PowerPoint writes UTF-8.
- Input class: 2, synthetic corruption.
- Owner task: T09.
- Test: `tests/xml/test_conversion_pieces.py::test_divergence_position_of_late_conversion_errors`
- Status: approved by owner 2026-11-19.

## DIV-011: slice assignment of an ancestor

- Behaviour: In lxml, `element[slice] = elements` checks for a cycle only when it reaches an assigned element that is `element` itself or one of its ancestors. When the operation appends because the slice runs to the end of the children, for example `a[1:] = [r]` on `<r><a><b/><c/></a></r>`, lxml has already removed the slice's old children before raising ValueError("cannot append parent to itself"). The tree is left as `<r><a><b/></a></r>`. When the operation inserts before an existing child, for example `a[0:1] = [r]`, lxml performs no check and links a cycle, corrupting its tree. rusty_pptx checks every assigned element before changing anything and raises the same ValueError with the same message; the tree is unchanged.
- Scope: Slice assignment whose sequence contains the target element or an ancestor of it.
- Input class: 3, crashes, hangs, resource-limit bypasses and state corruption.
- Owner task: T10.
- Test: `tests/xml/test_tree_differential.py::test_divergence_slice_assignment_of_ancestor` and `cargo:rusty-pptx-core::xml::tree_tests::replace_slice_rejects_ancestor_before_touching_tree`
- Status: approved by owner 2026-11-27.

## DIV-012: item assignment of an ancestor or of the element itself

- Behaviour: In lxml, `parent[i] = node` performs no cycle check: if `node` is `parent` or an ancestor of it, lxml links a cycle. If `node` is already `parent[i]`, lxml frees the node's tail text and then reads it (a use-after-free). rusty_pptx raises ValueError("cannot append parent to itself") for an ancestor, before changing anything. When `node` is already `parent[i]`, it removes the node's tail, which is what lxml removes before the freed memory is read, and changes nothing else.
- Scope: `element[index] = value` with `value` being the element, an ancestor of it, or the child already at that index.
- Input class: 3, crashes, hangs, resource-limit bypasses and state corruption.
- Owner task: T10.
- Test: `tests/xml/test_tree_differential.py::test_divergence_item_assignment_of_ancestor_or_self`
- Status: approved by owner 2026-11-27.

## DIV-013: a parsed root moved to another document

- Behaviour: lxml moves a document's root element into another document when it is appended or inserted there, for example when appending one part's root element into another part's tree. Upstream, the source part keeps its `_element` pointer to that element, which now lives in the other part, and serializes it from there. rusty_pptx keeps one tree per part and refuses to move a subtree that contains another document's parsed root element: it raises ValueError("cannot move a document's root element into another document") and neither document changes. Moving the root within its own document is allowed and matches lxml.
- Scope: Moving a part's root element (or an element containing it) into another part. python-pptx's own API never does this.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T10.
- Test: `tests/xml/test_tree_differential.py::test_divergence_root_moved_to_another_document`
- Status: approved by owner 2026-11-27.

## DIV-014: entity references moved to another document

- Behaviour: Parts are parsed with `resolve_entities=False`, so references to internal entities stay in the tree, as nodes or inside attribute values. When lxml moves such a reference into another document, the reference keeps pointing at the entity declaration in the source document's DTD. Once the source document is freed, this is a use-after-free (reproduced under macOS Guard Malloc), and the destination part has no declaration for the entity. rusty_pptx refuses the move: moving a subtree containing an entity reference node, or an attribute value holding an entity reference, into another document raises ValueError("cannot move entity references into another document"), and neither document changes. Moves within one document are unaffected.
- Scope: Parts whose XML declares internal entities in a DTD, which PowerPoint does not write.
- Input class: 3, crashes, hangs, resource-limit bypasses and state corruption.
- Owner task: T10.
- Test: `tests/xml/test_tree_differential.py::test_divergence_entity_reference_moved_to_another_document` and `cargo:rusty-pptx-core::xml::tree_tests::cross_document_entity_moves_refused`
- Status: approved by owner 2026-11-27.

## DIV-021: XPath variables

- Behaviour: rusty_pptx evaluates XPath 1.0 itself by porting libxml2 2.14 and otherwise matches lxml's results and error messages. lxml binds `$variables` from keyword arguments to `xpath()`. rusty_pptx cannot bind a variable, so every reference raises "Undefined variable", as lxml does when no value is passed. python-pptx's `BaseOxmlElement.xpath(xpath_str)` takes no variables, so variable binding is unreachable through the upstream API.
- Scope: Code that passes variables to `xpath()`.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T11.
- Test: `tests/xml/test_xpath_differential.py::test_divergence_variables_cannot_be_bound`
- Status: approved by owner 2026-11-27.

## DIV-022: EXSLT and extension functions

- Behaviour: rusty_pptx evaluates XPath 1.0 itself by porting libxml2 2.14 and otherwise matches lxml's results and error messages. lxml registers EXSLT functions for math, strings, sets, dates and regular expressions when a prefix maps to an EXSLT namespace. It also supports Python extension functions registered with lxml. rusty_pptx raises "Unregistered function" for every namespaced function.
- Scope: Code that calls EXSLT or extension functions in `xpath()`. python-pptx 1.0.2 does not.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T11.
- Test: `tests/xml/test_xpath_differential.py::test_divergence_extension_functions_are_not_registered`
- Status: approved by owner 2026-11-27.

## DIV-023: the DOCTYPE internal subset in XPath

- Behaviour: libxml2 links a document's internal DTD subset into the node tree that XPath walks. Through it, lxml returns comments written inside the internal subset, for example from `//comment()`, resolves `id()` through attributes declared as ID in an ATTLIST, and includes the replacement text of declared entities in the document node's string value (`string(/)`). On the `following::` and `preceding::` axes, it walks from an entity reference into the entity declarations. This can return nodes from the DTD, return garbage, or never terminate. rusty_pptx keeps the internal subset out of the XPath tree: such comments are not returned, `id()` finds only `xml:id` attributes, `string(/)` contains only the document's own text, and an entity reference is a leaf on every axis. Inside the document, entity references behave as in lxml: node tests never match them and string values include their expanded text. XPath evaluated with an entity reference itself as the context node is also outside parity, since lxml walks into the DTD from there.
- Scope: XML with a DOCTYPE internal subset. python-pptx parts never carry one, and the parser python-pptx uses does not resolve entities.
- Input class: 3, crashes, hangs, resource-limit bypasses and state corruption.
- Owner task: T11.
- Test: `tests/xml/test_xpath_differential.py::test_divergence_internal_subset_is_outside_the_xpath_tree`
- Status: approved by owner 2026-11-27.

## DIV-024: prefixes registered with `etree.register_namespace`

- Behaviour: When an element gets a name or attribute in a namespace that no ancestor declares, lxml chooses a prefix from a process-wide registry. The registry starts with nine built-in entries (`xml`, `html`, `xsl`, `rdf`, `wsdl`, `xs`, `xsi`, `dc`, `py`). Calls to `etree.register_namespace()` change it for the whole process. If the registry has no entry, lxml uses `ns0`, `ns1`, and so on. rusty_pptx follows only the built-in registry. Registrations made with `etree.register_namespace()` have no effect on it. For example, importing openpyxl registers `r` for the relationships namespace. In that process, python-pptx writes `r:id` on a newly created `a:hlinkClick` where rusty_pptx writes `ns0:id`. The XML means the same; only the prefix differs.
- Scope: Processes where a library or user code calls `etree.register_namespace()`, including processes that import openpyxl. This affects only namespaces not already declared on an ancestor.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T11.
- Test: `tests/xml/test_oxml_generated.py::test_divergence_lxml_prefix_registry_is_not_consulted`
- Status: approved by owner 2026-11-27.

## DIV-025: XPath number parsing on unverified platforms

- Behaviour: libxml2 reads an XPath number, whether a literal or an argument to `number()`, in two digit loops. The integer loop computes `ret = ret * 10 + digit` in two statements. The fractional loop computes `fraction = fraction * 10 + digit`. Whether the C compiler fuses each loop into a multiply-add instruction can change the last bit for numbers with 16 or more significant digits. Matching lxml therefore depends on how the libxml2 inside each wheel was compiled. Probes against lxml 6.1.3 / libxml2 2.14.6 confirm that macOS arm64 (clang) fuses only the fractional loop, Linux aarch64 (manylinux, GCC) fuses both, and x86_64 on macOS and Linux fuses neither. rusty_pptx matches all 6,002 probe numbers on each of these platforms. Windows x86_64 is expected to fuse neither loop and is checked by the CI hooks lane, which runs the same differential against the platform's lxml. Windows ARM64 remains unverified; rusty_pptx assumes neither loop is fused (MSVC). Other aarch64 systems, such as FreeBSD and Android, also remain unverified; rusty_pptx assumes the macOS behaviour (clang). On these unverified platforms, the last bit can differ from lxml.
- Scope: XPath numbers with 16 or more significant digits on Windows ARM64 and aarch64 systems other than macOS and Linux.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T11.
- Test: `tests/xml/test_xpath_differential.py::test_long_decimal_literals_and_numbers_match_lxml`
- Status: owner approval pending (due by T35).

## DIV-026: XPath `id()` on unreachable detached subtrees

- Behaviour: lxml frees a detached subtree when its last Python proxy dies, unless a proxy still points at a descendant. In that case, the subtree stays allocated and its `xml:id` entries stay in the document's ID table. If that descendant is then moved out, lxml does not revisit the subtree. It remains allocated, unreachable from any proxy or from the tree, and `id()` still returns its nodes. Moving the descendant to another document has the same effect. rusty_pptx reclaims the subtree at its next reclamation and forgets its `xml:id` entries, so `id()` returns no nodes for those entries. lxml frees the subtree later, when a proxy returned by `id()` dies. Until then, its entries also block duplicates: setting the same `xml:id` value on another element does not register it in lxml, while rusty_pptx has already forgotten the old holder and registers the new one. Later `id()` calls can differ for that reason. Matching lxml would require keeping a subtree that nothing can reach, which breaks the memory bound.
- Scope: Code that calls `id()`, including through `xpath()`, after detaching a subtree, holding only a descendant, and moving that descendant out. python-pptx 1.0.2 never calls `id()`. An unreachable subtree kept by lxml can block registration of the same `xml:id` value on a live element, so `id()` can differ until lxml frees the subtree. Detached trees reachable through a live proxy are outside this entry: both implementations keep them and `id()` agrees for their entries. This includes the root of a document created by `copy.deepcopy(el)` while a live element belongs to that document.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T11.
- Test: `tests/xml/test_xpath_differential.py::test_divergence_unreachable_subtree_keeps_its_ids_in_lxml` and `tests/xml/test_xpath_differential.py::test_divergence_unreachable_subtree_frees_in_lxml_once_observed`
- Status: approved by owner 2026-11-27.

## DIV-030: corrupt WEBP, AVIF and ICO files are classified approximately

- Behaviour: The Rust image probe follows Pillow 13.0.0's plugin registry in Pillow's order, but approximates three formats whose opening depends on decoders. WEBP uses a port of libwebp's demuxer, AVIF uses an ISO BMFF box walk and the primary `ispe` size, and ICO uses the directory and embedded PNG or DIB header. Valid files, including those followed by trailing bytes, are recognised with the correct format and size; python-pptx rejects them with `ValueError` from `ext` either way. For damaged files, the exception class or whether opening succeeds can differ from Pillow. Seeded mutants of one sample per format differed for roughly 12–19 percent of ICO files, 10 percent of AVIF files and under 1 percent of WEBP files. Six damaged files in `tests/corpus/image_divergences.json` pin the probe's current answers; the test fails if any answer changes.
- Scope: Damaged or crafted WEBP, AVIF and ICO files only. python-pptx cannot store these formats, so no valid input changes outcome.
- Input class: 2, synthetic corruption.
- Owner task: T20a.
- Test: `cargo:rusty-pptx-core::image::tests::div_030_decoder_backed_formats_are_approximate`
- Status: approved by owner 2026-11-27.

## DIV-041: interpreter arithmetic width on Windows

- Behaviour: FreeType stores interpreter stack values and some fixed-point intermediates, including the IUP scale from `FT_DivFix`, in `FT_Long`. rusty_pptx uses the same platform width: 64 bits on macOS and Linux, 32 bits on Windows, where Pillow's wheels use MSVC. On macOS, outcomes match Pillow for `m01057_prep_Carlito-BoldItalic`, whose MUL produces 15,542,318,080, and `m02723_fpgm_NotoSans-Regular`, whose IUP scale leaves the 32-bit range. The stored `ft_long_32` outcomes are historical rusty_pptx results. The Windows gate now requires live Pillow outcomes for these two inputs. The Windows comparison remains unverified.
- Scope: Windows only. Damaged bytecode whose arithmetic leaves the 32-bit range: 2 of the 8,000 damaged fonts. No valid test font is affected.
- Input class: 2, synthetic corruption.
- Owner task: T22a.
- Test: `cargo:rusty-pptx-core[test:font_metrics]::damaged_bytecode_matches_pillow`
- Status: owner approval pending (due by T35).

## DIV-047: interpreter coordinates beyond 32 bits

- Behaviour: rusty_pptx previously stored control value table entries, storage area entries and zone coordinates in 32 bits. Control value table and storage area entries now follow FreeType's `FT_Long` width: 64 bits on macOS and Linux, 32 bits on Windows. The earlier mutant `r3_wide_cvt_storage_fpgm_NotoSans-Regular` now matches Pillow and is a must-match mutant of `damaged_bytecode_matches_pillow`. Zone point coordinates and the distances computed from them remain 32-bit, using the vendored skrifa interpreter's `F26Dot6`, while FreeType's `FT_F26Dot6` and `FT_Pos` are `FT_Long`. A damaged font program that moves a point by a value beyond 32 bits, producing a coordinate beyond about 33.5 million pixels, gives FreeType a bounding box that rusty_pptx cannot represent. Pillow then narrows that 64-bit box to a C int. For Carlito-Italic with two `fpgm` byte edits (offsets 18448 -> 127 and 17564 -> 128), at 1 ppem with the first corpus text, Pillow's top is -134701924 and rusty_pptx's is -19565822.
- Scope: Found on 4 of 11,400 fonts with damaged `fpgm`, `prep` or glyph programs in one 60-second random run over those tables (seed 42); none of 9,100 fonts with damaged `fpgm`, `prep`, `cvt` or `maxp` in another run (seed 41), and none of 7,900 fonts with any damaged table (seed 31). One more of 8,000 fonts with any damaged table (seed 2026112002) shows it, and one of 8,900 with any damaged table or table directory (seed 2026112103). The six are the mutants `t22c_wide_coordinates_*` in `tests/corpus/font_tables_pending.json`. No valid test font is affected: all 13 fonts match at sizes 1 to 72. Windows is expected to match on these because `FT_Long` is 32 bits there, but this is unverified.
- Input class: 2, synthetic corruption.
- Owner task: T22f.
- Test: `cargo:rusty-pptx-core[test:font_metrics]::wide_interpreter_values_pending`
- Status: approved by owner 2026-11-27.
- Status note: T22f assessed the scope of retyping zone coordinates to 64 bits to match FreeType's `FT_Pos`, which is `FT_Long` on LP64. The vendored skrifa TrueType interpreter uses read-fonts' 32-bit `F26Dot6` in 274 places across 17 files under `vendor/skrifa/src/outline/glyf`, covering zone arrays, projection and rounding arithmetic, scaler memory and the scaled outline; the fixed-point helpers would also have to follow FreeType's 64-bit wrapping semantics operation by operation. This requires a local 64-bit `F26Dot6` and changes across a glyf module of about 13,700 lines, with six pinned mutants, `t22c_wide_coordinates_*`, as the only evidence; it does not fit T22f and has not been started. Owner T22f and due T30 remain unchanged. The test pins rusty_pptx's current outcome and fails if it changes or starts matching Pillow.

## DIV-048: TrueType autofit on faces with damaged table directories

- Behaviour: Four pinned mutants with damaged table directories still produce bounding boxes that differ from Pillow 13.0.0. The autohinter uses HarfRust 0.16.2 to shape blue-zone clusters, including Malayalam MN conjuncts shaped through `morx`. Glyph style coverage still uses handwritten GSUB and GPOS logic. For glyph outlines, the autohinter analyzes signed 16-bit coordinates and scales the original coordinates. The wide-coordinate Mini-TT `glyf` mutant now matches Pillow and is in `tests/corpus/font_tables_expected.json`.
- Scope: On this macOS machine, `scripts/autohint_scan.py --set system` reported 11,732 of 11,734 cells exact across 421 faces, using four texts at seven sizes and counting each of two unopened faces once. All six pinned bounding boxes match Pillow across Kannada MN and Malayalam MN at 9 and 12 px. The test checks each font where installed.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T22d.
- Test: `cargo:rusty-pptx-core[test:font_metrics]::autohinted_damaged_tables_pending`, `cargo:rusty-pptx-core[test:font_metrics]::autohinted_complex_script_clusters_match_pillow` and `cargo:rusty-pptx-core[test:font_metrics]::damaged_tables_match_pillow`
- Status: approved by owner 2026-11-29.
- Status note: `tests/corpus/font_tables_pending.json` pins the differing outcomes for Carlito-Bold, DejaVuSans-BoldOblique, NotoSans-Regular and Mini.ttc. The cause of those differences remains open. Complex-script glyphs beyond the pinned cases and damaged inputs beyond the tested corpus remain unmeasured with these changes.

## DIV-052: ZIP container bytes

- Behaviour: python-pptx writes each member through `zipfile` with the current local time as its timestamp and compresses with the system zlib at its default level. rusty_pptx stamps every member 1980-01-01 00:00:00, so saving the same package twice gives identical bytes. It deflates with zlib-rs (pure Rust) at level 6; its compressed bytes can differ from zlib's (measured +0.19% size on the benchmark deck), though they inflate to the same payload. Member names, order, compression method (deflate), file attributes (`0o600`) and decompressed content are the same as python-pptx's.
- Scope: Every saved package; only ZIP framing differs, not any member's content.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T12.
- Test: `tests/opc/test_divergences.py::test_divergence_fixed_zip_timestamps`
- Status: approved by owner 2026-11-27.

## DIV-054: deep relationship chains

- Behaviour: python-pptx walks the relationship graph recursively at open (`_PackageLoader._xml_rels`) and when saving or listing parts (`iter_rels`). A chain of parts each related to the next that is deeper than Python's recursion limit (about 1,000) makes open raise `RecursionError`. rusty_pptx walks the graph iteratively in the same depth-first order, so such packages open and save. Shallower graphs produce the same parts and members in the same order as python-pptx.
- Scope: Packages with relationship chains deeper than the Python recursion limit, for example one slide hyperlinked to the next across more than a thousand slides.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T12.
- Test: `tests/opc/test_divergences.py::test_divergence_deep_relationship_chains_open`
- Status: approved by owner 2026-11-27.

## DIV-056: legacy Zstandard frames

- Behaviour: python-pptx reads ZIP members compressed with method 93 (Zstandard) through `zipfile` and, on CPython 3.14 and later, `compression.zstd`, whose system libzstd decodes pre-2016 v0.5, v0.6 and v0.7 frames when built with legacy-format support. rusty_pptx does not port these legacy decoders, so it raises `ZstdError` with the message "Unable to decompress Zstandard data: Unknown frame descriptor" where python-pptx opens a valid v0.7 member and reads its bytes. For a modern frame body with a v0.6 or v0.7 magic, python-pptx's libzstd reports "Unsupported frame parameter" or "Error (generic)", respectively, while rusty_pptx reports "Unknown frame descriptor" for both. Office and `zipfile` never write these legacy frames.
- Scope: Zstandard members (method 93) starting with a v0.5–v0.7 magic (`25 b5 2f fd`, `26 b5 2f fd`, or `27 b5 2f fd`), on CPython 3.14+ whose libzstd has legacy support. Without legacy support, python-pptx raises the same error as rusty_pptx. All other Zstandard behaviour, including current-format frames, error texts and damaged-frame output, matches.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T12.
- Test: `tests/opc/test_divergences.py::test_divergence_legacy_zstd_frames`
- Status: approved by owner 2026-12-02.
- Status note: Accepted for the first release. Reading legacy v0.5–v0.7 frames is outside the first-release compatibility scope.

## DIV-057: BMI2 Huffman loop parity

- Behaviour: On x86-64 CPUs with BMI2, libzstd 1.5.7 decodes four-stream Huffman literals with an assembly fast loop, while rusty_pptx ports the C loop, checked bit for bit against libzstd on arm64 and its non-BMI2 path on x86-64. No comparison with the assembly loop has run on real BMI2 hardware, so identical bytes and errors for damaged Huffman streams remain unverified until the CI job `opc-zstd-bmi2` runs the Zstandard mutation differential.
- Scope: damaged Zstandard members (method 93) with four-stream Huffman literals, on CPython 3.14+ on x86-64 CPUs with BMI2. Valid frames and all other machines are unaffected.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T12.
- Test: `tests/opc/test_zstd_corpus.py::test_damaged_frames_decode_like_libzstd`, run by the CI job `opc-zstd-bmi2` on an `ubuntu-latest` x86-64 runner; `tests/opc/test_zstd_corpus.py::test_this_runner_has_bmi2` asserts BMI2 support.
- Status: owner approval pending (due by T31).
- Status note: approval pending (owner); owner T12; due T31.

## DIV-061: a package after an internal panic

- Behaviour: python-pptx is pure Python and has no equivalent. If a Rust panic interrupts a change to a package, rusty_pptx raises pyo3's `PanicException` for that call and marks the package unusable because the change may be half-applied. The panic indicates a bug in rusty_pptx. Every later read, write or save of that package raises `RuntimeError("the package is unusable: a Rust panic interrupted a change to it (<panic message>)")`, with the panic message appended in parentheses. Other packages are unaffected. A panic during a read does not mark the package unusable.
- Scope: Only after a rusty_pptx bug; never reached by correct use.
- Input class: 3, crashes, hangs, resource-limit bypasses and state corruption.
- Owner task: T13.
- Test: `tests/binding/test_handle.py::test_panic_in_a_write_poisons_the_package`
- Status: approved by owner 2026-11-27.

## DIV-062: Work budget for compound embedded bitmaps

- Behaviour: FreeType limits compound embedded-bitmap recursion depth to 100 but does not bound total work. rusty_pptx limits each glyph to 134,217,728 image loads and 268,435,456 work units, counting each load, each scanned index range or glyph entry, and each KiB of compressed PNG input plus estimated RGBA output. PNG validation results are memoized per decoder by image offset, length, width and height, while every reference is still charged. Exceeding either limit returns invalid composite glyph; a face with outlines can fall back to its outline. This bounds repeated range scans and PNG work as well as component fan-out. The original load limit allowed Mini-dag20 to load 67,368,421 images and match the recorded Pillow result; added work charging may refuse a different class of expensive files within the original load limit.
- Scope: Embedded bitmap glyphs in EBLC/EBDT, bloc/bdat or CBLC/CBDT whose component loads, index scans or PNG work exceed a per-glyph limit. Pillow may eventually produce a bitmap where rusty_pptx reports an error or uses an outline. Mini-dag100 reaches the budget, but is not a worst case for range scans or PNG decoding. The T30b range-scan regression adds 32 unused index ranges and timed out after three seconds before work accounting.
- Input class: 3, crashes, hangs, resource-limit bypasses and state corruption.
- Owner task: T22e.
- Test: `tests/test_t30b_regressions_font_image.py::test_t30b_168_bitmap_range_scans_have_bounded_work`, `cargo:rusty-pptx-core::fonts::sbit::work_budget_tests::png_input_and_output_are_charged_before_decode`, `cargo:rusty-pptx-core[test:font_metrics]::compound_bitmap_fan_out_is_bounded` and `cargo:rusty-pptx-core[test:font_metrics]::bitmap_strikes_match_pillow`
- Status: approved by owner 2026-11-29.

## DIV-063: A font file truncated while open

- Behaviour: rusty_pptx reads font files up to and including 8 MiB into a heap snapshot on every platform. A zero-length file yields an empty heap buffer. Linux, macOS and Windows use a private, read-only mapping for files larger than 8 MiB. All other platforms read files of every size into memory.
- Scope: This applies to fonts opened by path, including those cached by rendered_size. Later truncation or in-place writes leave a heap snapshot intact. For a mapped font on Linux, accessing a page wholly beyond the new end of the file can terminate the process with SIGBUS, as it can in Pillow. On macOS the private mapping survives truncation. Windows rejects truncation while the mapped section exists. In-place writes can change the bytes visible through a private mapping.
- Input class: 3, crashes, hangs, resource-limit bypasses and state corruption.
- Owner task: T22e.
- Test: `cargo:rusty-pptx-core[test:font_metrics]::a_font_file_truncated_while_open_is_measured_as_pillow` and `cargo:rusty-pptx-core[test:font_metrics]::a_font_file_truncated_while_open_is_measured_as_pillow_rendered_size`
- Status: owner approval pending (due by T35).
- Status note: T22e owner approval remains pending, due T35. The decision is whether to avoid a full heap copy for large fonts while accepting the Linux SIGBUS risk and possible changes to mapped bytes after in-place writes. The referenced macOS tests use a DejaVuSans.ttf fixture below the mapping threshold and cover the heap-backed case.

## DIV-070: element helper strings and XPath smart-string representation

- Behaviour: For an XPath string `s`, `type(s) is lxml.etree._ElementUnicodeResult` and `isinstance(s, lxml.etree._ElementUnicodeResult)` are both true in python-pptx and both false in rusty_pptx. rusty_pptx defines its own class with the same name and module. On the rusty_pptx class, `is_attribute`, `is_text`, `is_tail` and `attrname` are properties. On the class in lxml 6.1.3, they are get-set descriptors. `type(s).getparent` is a descriptor object in rusty_pptx and a function that serves as a descriptor in python-pptx. `type(s).getparent(s)` works in both. In rusty_pptx, `s.__module__` returns `"lxml.etree"` and `str.__new__(type(s), text)` succeeds. In python-pptx, these operations raise `AttributeError` and `TypeError`, respectively. `type("Child", (type(s),), {})` creates a subclass in rusty_pptx and raises `TypeError` in python-pptx. On CPython 3.13, `type(s).__basicsize__` is 72 in rusty_pptx and 88 in lxml 6.1.3. In rusty_pptx, `s.__reduce_ex__` returns a restore function from rusty_pptx and a one-element argument tuple. In python-pptx, it returns `copyreg.__newobj__` and a tuple containing the class and text. For protocol 0 or 1, `s.__reduce__()` returns a tuple in rusty_pptx and raises `TypeError` in python-pptx. Unpickling requires rusty_pptx to be importable for a rusty_pptx string and lxml for a python-pptx string. `pickle.dumps(type(s))` succeeds in python-pptx and raises `PicklingError` in rusty_pptx because the name in the declared module refers to the lxml class. Both implementations return XPath strings to callers as chart series names, for example through `chart.plots[0].series[0].name`.
- Scope: Code that tests the class identity of XPath strings, including chart series names, inspects their attributes, descriptors, sizes or reduction values, subclasses or pickles their class, calls `str.__new__` directly on their class, or unpickles them in another environment. python-pptx itself only compares them as strings.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T14.
- Test: `tests/test_t14_divergences.py::test_div_070_what_remains_of_smart_strings_and_xml_strings`
- Status: approved by owner 2026-12-02.
- Status note: Accepted for the first release. XPath strings and chart series names retain the native type. The documented class identity, introspection and pickle differences are accepted. lxml is not required.

## DIV-071: assigning an element's tag

- Behaviour: After `el.tag` changes on a registered element, `type(el)` and the class name in `repr(el)` still identify the original class in both implementations, and the members xmlchemy generates for that class keep answering on the wrapper, also for a method bound before the change. The conversion of an attribute value assigned through a member, and the members that rusty_pptx's engine runs for a hand-written member (`has_custom_geometry`, `prst`, a `get_or_add_*` method), follow the class of the current tag in rusty_pptx and the original class in python-pptx; a renamed element can therefore answer `AttributeError` where python-pptx answers. A hand-written descriptor reached by `super(Class, el)` still dispatches its native operation by the current tag. A new wrapper uses the class for the new tag in both implementations (`CT_Connector` for `p:cxnSp`). When `el.tag` is assigned an instance of a `str` or `bytes` subclass, reading `el.tag` returns the assigned object in python-pptx and an equal plain `str` or `bytes`, respectively, in rusty_pptx.
- Scope: Code that renames a registered element and then calls a hand-written member, including through `super()`, sets an attribute whose conversion differs between the two classes, or assigns a `str` or `bytes` subclass instance to `element.tag` and checks the type or identity of the value it reads back. The python-pptx API never assigns `element.tag`.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T14.
- Test: `tests/test_t14_divergences.py::test_div_071_a_renamed_element_answers_as_the_class_of_its_new_tag`
- Status: approved by owner 2026-12-02.
- Status note: Accepted for the first release. After a registered element is renamed, hand-written methods and attribute conversion use the current tag. Assigned str and bytes subclasses are read back as plain values.

## DIV-072: Recursion limit in package relationship traversal

- Behaviour: python-pptx nests one generator per part during traversal. At the default recursion limit, `OpcPackage.iter_parts()` and `OpcPackage.iter_rels()` both finish on a chain of 300 parts and both raise `RecursionError` on a chain of 2,000 parts. rusty_pptx uses an explicit stack, and both iterators traverse the full chain at depths of 2,000 and 20,000 parts. Both methods return generator objects in python-pptx. For either iterator `it` in rusty_pptx, `inspect.isgenerator(it)` is `False`, `inspect.getgeneratorstate(it)` raises `AttributeError` and `weakref.ref(it)` raises `TypeError`. Its `send`, `throw` and `close` methods behave as a generator's do. When a part supplies a relationship collection other than rusty_pptx's own, rusty_pptx traverses its `values()`. For a part from another package, rusty_pptx copies its relationships into the traversed package once, when the first item is requested. Later edits to those relationships in the other package are invisible to the rusty_pptx traversal. python-pptx shares the part objects, so its traversal sees those edits.
- Scope: Code that walks a relationship chain thousands of parts deep, lowers the recursion limit and relies on `RecursionError`, checks whether either iterator is a generator, inspects its generator state, takes a weak reference to it, or edits relationships in another package during a walk that reaches a part from that package. Decks written by PowerPoint have shallow relationship graphs.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T14.
- Test: `tests/test_t14_divergences.py::test_div_072_a_chain_of_parts_deeper_than_the_recursion_limit`
- Status: approved by owner 2026-12-02.
- Status note: Accepted for the first release. Package relationship traversal retains the native iterators and explicit stack. The documented generator introspection differences and the snapshot of another package's relationships at the first read are accepted.

## DIV-074: part blob identity and native class internals

- Behaviour: For a part loaded from a file path, each read of `part.blob` returns a new, equal `bytes` object in `rusty_pptx` and the same object in `python-pptx`. Both return the original object for a truthy blob passed to `Part` or assigned to `part.blob`. Both return `b''` for any falsy blob. Methods and properties of the native `Part`, `XmlPart`, `OpcPackage`, `Package` and relationship classes raise a descriptor `TypeError` when called on an object of the wrong type, where `python-pptx` raises `AttributeError`. Subtype errors from `Part.__new__` and `OpcPackage.__new__` name the native class in `rusty_pptx` and `object.__new__` in `python-pptx`. `vars(part)` is empty in `rusty_pptx` and contains `_blob`, `_content_type`, `_package` and `_partname` in `python-pptx`. All four attributes are readable in both. `repr(Part)` names `rusty_pptx.opc.package.Part` in `rusty_pptx` and `pptx.opc.package.Part` in `python-pptx`. When a registered part class's `load` returns an object that is not a `Part`, both implementations finish loading all parts before handling that object. For an object of type `X`, `rusty_pptx` always raises `AttributeError: 'X' object has no attribute 'load_rels_from_xml'`. `python-pptx` keeps the object and calls `load_rels_from_xml(rels, parts)` on it. Opening accepts an object that implements the method and raises `TypeError` if the attribute exists but is not callable. In the tested thumbnail case, following the relationship with `part_related_by` then raises `AssertionError` in python-pptx.
- Scope: These differences affect code that relies on `part.blob is part.blob` for a part loaded from a file path, calls part, package or relationship methods or properties on objects of the wrong type, inspects subtype error messages, `vars(part)` or `repr(Part)`, or registers a part class whose `load` returns an object that is not a `Part`.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T14.
- Test: `tests/test_t14_divergences.py::test_div_074_part_edges` and `tests/test_t14_divergences.py::test_div_074_load_results_and_falsy_blobs`
- Status: approved by owner 2026-12-02.
- Status note: Accepted for the first release. A registered loader must return a Part. Opening continues to raise AttributeError for other objects, including those with a callable load_rels_from_xml. For a part loaded from a file path, reads preserve byte values without preserving object identity. The documented differences in vars, repr, wrong-receiver errors and subtype-construction errors are accepted.

## DIV-080: package version follows the rusty-pptx release

- Behaviour: `rusty_pptx.__version__` reports the rusty-pptx release version, currently `"0.1.0"`, rather than python-pptx 1.0.2's `pptx.__version__` value of `"1.0.2"`. The value matches the installed rusty-pptx wheel's metadata version.
- Scope: Code that compares the version to the python-pptx release notices this difference.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T15.
- Test: `tests/test_t15_divergences.py::test_div_080_version_is_the_release_version`
- Status: approved by owner 2026-11-27.

## DIV-082: package class text names the real import root

- Behaviour: Core-property text setters store `str(value)`, and the `revision` setter includes the invalid value's text in its error. For a package class object such as `Emu`, upstream produces `<class 'pptx.util.Emu'>`; rusty_pptx produces `<class 'rusty_pptx.util.Emu'>`. Saved `core.xml` text and errors such as `revision property requires positive int, got '<class 'rusty_pptx.util.Emu'>'` therefore name the real import root. CPython derives this text from the class's `__module__`. Matching upstream would require a false `__module__`, breaking pickling, `importlib` lookups, and other uses of the class. All other behavior is identical, including validation results and messages naming an instance's type as `<class 'pptx.util.Pt'>`.
- Scope: Code that passes a package class object itself, such as `Emu`, `Pt`, `Length`, or `lazyproperty`, to a core-property text setter such as `author`, `title`, or `keywords`, or as an invalid `revision` value, notices this difference.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T15.
- Test: `tests/test_t15_divergences.py::test_div_082_package_class_text_names_the_real_import_root`
- Status: approved by owner 2026-11-27.

## DIV-083: error text differs for lone surrogates and nested string conversion

- Behaviour: For a class whose own `__module__` is `rusty_pptx.review` followed by a lone surrogate, upstream's core-property timestamp and slide-size errors name the class under `pptx.review` followed by the same surrogate; rusty_pptx retains `rusty_pptx.review` followed by the surrogate. The binding decodes the module as UTF-8 to test the `rusty_pptx` root and treats a decode failure as a module outside the package. Modules without a surrogate are canonicalised exactly as upstream. In missing-package `PackageNotFoundError`, missing-member `KeyError`, and unexpected-keyword-argument messages, PyO3's display also differs from upstream's `%s` formatting. If a user `__str__` returns a `str` subclass whose own `__str__` raises `RuntimeError`, upstream calls the original `__str__` once and reads the returned text directly. rusty_pptx calls `str()` again on the returned subclass, substitutes `<unprintable Text object>` for a subclass named `Text`, and reports an unraisable `RuntimeError`. Lone-surrogate text in these same messages is read lossily by Rust `format!`, producing `U+FFFD` where upstream preserves the surrogate. The timestamp setters still raise `ValueError`, and the slide-size setters still raise `TypeError`. The exception type, phase, and verdict are identical to upstream in all three cases.
- Scope: Synthetic inputs that assign a class whose own `__module__` contains a lone surrogate under `rusty_pptx` to `created`, `modified`, `last_printed`, `slide_width`, or `slide_height`, or reach missing-package, missing-member, or unexpected-keyword-argument error formatting with a user `__str__` that returns a `str` subclass whose own `__str__` raises, or with text containing a lone surrogate, notice these differences.
- Input class: 2, synthetic corruption.
- Owner task: T15.
- Test: `tests/test_t15_divergences.py::test_div_083_package_module_with_surrogate_keeps_its_own_root` and `tests/test_t15_divergences.py::test_div_083_display_of_a_str_subclass_calls_str_again`
- Status: approved by owner 2026-11-27.

## DIV-084: fixed chart workbook core-property timestamps

- Behaviour: python-pptx's `chart_data.xlsx_blob`, using XlsxWriter 3.3.1, writes the current UTC time into `docProps/core.xml` as `dcterms:created` and `dcterms:modified`. rusty_pptx writes `1980-01-01T00:00:00Z`, the same date as the ZIP member timestamps, so equal chart data gives equal bytes. Every other workbook member is byte-identical to XlsxWriter's.
- Scope: Every chart workbook produced through `chart_data.xlsx_blob`; inspecting `docProps/core.xml` or comparing workbook bytes exposes the fixed timestamps.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T25b.
- Test: `tests/test_t25b_divergences.py::test_div_084_workbook_timestamp_is_fixed`
- Status: approved by owner 2026-11-27.

## DIV-085: chart workbook ZIP framing

- Behaviour: python-pptx compresses every chart workbook member with the system zlib at its default level. rusty_pptx deflates with `zlib-rs`. Static members such as `xl/workbook.xml` use level 6 and are compressed once. Generated members such as `xl/styles.xml` use level 1, as do the worksheet and shared strings. Compressed bytes and sizes differ: per-workbook members are about 25% larger, adding roughly 0.4 KB per workbook. Every member inflates to the same bytes. Member names, order, compression method (deflate), timestamps (`1980-01-01`) and attributes (`0o600`) are the same as python-pptx's. A workbook that would need ZIP64 raises `FileSizeError` with XlsxWriter's text.
- Scope: Every chart workbook; consumers that inspect or compare ZIP framing notice the different compressed bytes and sizes.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T25b.
- Test: `tests/test_t25b_divergences.py::test_div_085_workbook_members_are_deflated_and_repeatable` and `cargo:rusty-pptx-core[test:xlsx_differential]::every_member_matches_upstream`
- Status: approved by owner 2026-11-27.

## DIV-086: chart data text semantics, recursion limits and constructor introspection

- Behaviour: In python-pptx 1.0.2, XlsxWriter calls `token.startswith("=")` and evaluates `token == ""` on a series value, so a `str` subclass whose `startswith` raises `RuntimeError("startswith ran")` makes `xlsx_blob` raise that exception, and a `str` subclass whose `__eq__` returns `True` is written as a blank cell. rusty_pptx reads a `str` subclass as plain `str` data and calls none of its methods, so it writes the text as an ordinary shared string and raises nothing. For a string containing the lone surrogate `U+D800`, both libraries raise `UnicodeEncodeError` with `"'utf-8' codec can't encode character '\ud800' in position N: surrogates not allowed"` when the workbook is closed, after all writes. python-pptx reports the character's position in the XML member being encoded (`195` in the probe, for a series value consisting of that character with one category), while rusty_pptx reports its index in the string (`1` for `"a"` followed by the surrogate); the exception type, message text apart from `N`, and phase are the same. Probed on CPython 3.9.25, 3.12.12, 3.13.11 and 3.14.2, rusty_pptx implements category hierarchy reads (`depth`, `leaf_count`, `idx`, `index`, `levels` and `xlsx_blob` over them) with an explicit stack and charges the interpreter's recursion counters per virtual frame, calibrated on CPython 3.13. On other versions, the point where `RecursionError` is raised differs from python-pptx's; none of these synthetic cases crashes rusty_pptx. On CPython 3.9.25 at recursion limit `1000`, python-pptx raises `RecursionError` at `350` levels for `Categories.leaf_count`, `365` for `Category.leaf_count` and `430` for `xlsx_blob`, where rusty_pptx answers. For `levels` on CPython 3.9, both raise `RecursionError`, but python-pptx reports `"maximum recursion depth exceeded"` and rusty_pptx reports `"maximum recursion depth exceeded while calling a Python object"`. On CPython 3.12.12 at recursion limit `10000`, python-pptx answers `Categories.leaf_count` and `xlsx_blob` for a chain of `4961` levels and for five top-level categories of `4961` levels each, while rusty_pptx answers up to `4960` levels and raises `RecursionError` at `4961`. This difference occurs because rusty_pptx's C-recursion charge for leaf counts was fitted on CPython 3.13, where both libraries stop at the same depth. On CPython 3.12.12 and 3.13.11 at recursion limit `1000`, for a category chain followed by `add_series` and `xlsx_blob`, python-pptx raises `RecursionError` from `497` levels because its workbook writer's `levels` walk runs four writer frames deeper (`xlsx_blob`, `_populate_worksheet`, `_write_categories` and `levels`). rusty_pptx answers through `498` levels and raises `RecursionError` from `499`, the same depth as a direct read of `levels`. On CPython 3.14.2, python-pptx answers `depth` for a chain of `limit + 1` levels while rusty_pptx raises `RecursionError`; for `leaf_count` of a `25000`-level chain at limit `100000`, python-pptx raises `RecursionError` with `"Stack overflow (used 8144 kB)"` while rusty_pptx answers `1`. python-pptx itself crashes with a signal on CPython 3.9 at recursion limits of `10000` and above. For a `Category` subclass whose `depth`, `leaf_count` or `idx` property returns the corresponding `super()` property, python-pptx answers `4000` for the depth of a `4000`-level chain on CPython 3.13 at limit `10000`, while rusty_pptx raises `RecursionError` because it calls the subclass getter through Python at each level and holds one more C-recursion unit for each native entry, so it stops sooner than python-pptx on a chain that deep. The message is `"maximum recursion depth exceeded"`, followed by `" while calling a Python object"` when a C call of the interpreter, not a frame, is the one that fills the counter. The same difference occurs on CPython 3.12, and on CPython 3.9 at `400` levels with limit `1000`. In measurements on CPython 3.13.11, macOS arm64, the synthetic case uses a foreign element whose `__getattr__` re-enters the same native accessor, for example `Font(Foreign(d)).bold` where `Foreign.__getattr__` returns `Font(Foreign(d - 1)).bold`; `BaseShape.left` and `TextFrame` accessors behave the same. Every native entry in `rusty_pptx` first takes a guard that holds 4 C-recursion units on top of the interpreter's own, because 1 native level costs 2576 bytes of C stack against 848 bytes for a `python-pptx` level; each native entry also counts as 1 Python frame against `sys.getrecursionlimit()`. With `sys.setrecursionlimit(100000)` on the main thread, `python-pptx` returns `None`, or an `int` for the shape getters, at depths 500 and 3000, while `rusty_pptx` returns up to depth 1427 and raises `RecursionError` from depth 1428: 10000 C units allow 7 units per level, the interpreter's 3 plus the guard's 4. At the default limit 1000, both raise `RecursionError` at the same depth. At each entry, `rusty_pptx` also checks the stack remaining for the thread and raises `RecursionError` when less than 64 KiB remains, so it raises no signal on a 1 MiB thread at limit 1000 or on a 6 MiB main stack at limit 100000, whereas `python-pptx` dies with a segmentation fault on a main stack of 1 MiB or 2 MiB. For ordinary input, the class 2 divergence (owner approval pending) is that `rusty_pptx` counts a native getter as 1 Python frame while `python-pptx`'s property chains for `shape.left`, `shape.name` and `shape.text_frame.text` hold more frames, so when the caller is within 9 frames of the limit for `left`, or within 5 frames for `name` and `text_frame.text`, `rusty_pptx` returns the value where `python-pptx` raises `RecursionError`. Across 40,000 random cases (a textbox nested 0 to 11 groups deep, limits 60 to 5000, seed 20261124), there were 2,819 differences, all of this form, and none for `part` or `part.package`, whose chains match `python-pptx` at every distance from the limit.
- Scope: Synthetic chart data with series values that are `str` subclasses whose `startswith` raises or whose `__eq__` returns `True`, or strings containing the lone surrogate `U+D800`. Synthetic code that uses hierarchies near, at or beyond the interpreter's recursion limit, including leaf-count reads and workbook generation after `add_series`, routes a `Category` subclass's hierarchy properties through `super()`, reads `Font`, `BaseShape` or `TextFrame` accessors over a foreign element whose `__getattr__` re-enters them, or reads `shape.left`, `shape.name` or `shape.text_frame.text` within 9 frames of the recursion limit.
- Input class: 2, synthetic corruption.
- Owner task: T25b.
- Test: `tests/test_t25b_divergences.py::test_div_086_str_subclass_methods_are_not_called`, `tests/test_t25b_divergences.py::test_div_086_lone_surrogate_text_fails_when_the_workbook_closes`, `tests/test_t25b_divergences.py::test_div_086_constructors_are_native_and_the_class_signature_is_inherited`, `tests/test_t25b_divergences.py::test_div_086_super_getter_chain_hits_the_recursion_limit`, `tests/test_recursion_c_stack.py::test_div_086_foreign_accessor_reentry_stops_sooner_at_a_high_limit` and `tests/test_recursion_c_stack.py::test_div_086_ordinary_getters_answer_within_a_few_frames_of_the_limit`
- Status: approved by owner 2026-11-27.

## DIV-087: chart workbook worksheet hooks require XlsxWriter

- Behaviour: The restored worksheet extension hooks use XlsxWriter when invoked, but XlsxWriter is not a runtime dependency of rusty_pptx. A candidate-only installation without XlsxWriter raises ModuleNotFoundError on _open_worksheet or when generating a workbook with an overridden worksheet hook. The default native workbook path does not require XlsxWriter.
- Scope: Candidate-only installations that use the workbook worksheet hooks without separately installing XlsxWriter.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T30b.
- Test: `tests/test_ck31_workbook_hooks.py::test_div_087_hook_requires_xlsxwriter_when_absent`
- Status: approved by owner 2026-12-02.
- Status note: Accepted for the first release. Install XlsxWriter separately to use custom worksheet hooks. Default chart workbooks are generated by the native writer.

## DIV-088: positional-only receiver in the signature of a slot dunder that takes only self

- Behaviour: In rusty_pptx, a slot dunder that takes only `self`, such as `__len__`, reports the slot-wrapper signature `(self, /)` where python-pptx 1.0.2 reports `(self)`; the interpreter calls the slot directly, which a descriptor in its place would stop. The unbound signature of every other native method with a ledger row reads `(self, idx)` as python-pptx's does (K1). All parameter names, defaults and keyword calls match python-pptx.
- Scope: Synthetic code that introspects the signature of a slot dunder that takes only `self`, such as `__len__`, on any rusty_pptx native class.
- Input class: 2, synthetic corruption.
- Owner task: T30.
- Test: `tests/test_t25b_divergences.py::test_div_088_len_reports_the_slot_wrapper_signature`
- Status: approved by owner 2026-11-27.

## DIV-091: slide collection iterators are not generator objects

- Behaviour: `iter(prs.slides)`, `iter(prs.slide_masters)`, `iter(prs.slide_layouts)`, `SlideLayout.iter_cloneable_placeholders()`, and iteration over `LayoutPlaceholders` return generator objects upstream and native iterator objects here. The only difference is their type: here, `inspect.isgenerator()` returns `False` and the iterators are not instances of `types.GeneratorType`. Their `send()`, `throw()`, and `close()` methods behave as a generator's do. Both packages defer reads until the first item is requested and yield items in the same order. After an iteration error or exhaustion, every later `next()` raises `StopIteration` in both packages.
- Scope: Code that checks the type of these iterators, for example with `inspect.isgenerator()` or `isinstance()` against `types.GeneratorType`, notices this difference.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T16.
- Test: `tests/test_t16_divergences.py::test_div_091_slide_collection_iterators_are_not_generators`
- Status: approved by owner 2026-11-27.

## DIV-092: packages retain relationship targets that are not parts until the package is freed

- Behaviour: After the last relationship to an object that is not a `Part` is removed and the caller holds no reference to it, `python-pptx` allows the object to be garbage collected. `rusty_pptx` keeps every such object it has ever related to until the package itself is freed. Parts of another presentation are no longer kept this way.
- Scope: Only code that relates objects that are not parts notices this, through `weakref`, garbage-collection timing, or memory use.
- Input class: 2, synthetic corruption.
- Owner task: T16.
- Test: `tests/test_t16_divergences.py::test_div_092_a_package_keeps_targets_that_are_not_parts`
- Status: approved by owner 2026-11-27.

## DIV-093: relationship iterators differ in copying, pickling, and representation

- Behaviour: In `python-pptx`, the iterator is a built-in `dict_keyiterator`; `copy.copy(it)` preserves its current position, and `pickle.dumps(it)` succeeds. In `rusty_pptx`, it is a native class that also reports itself as `dict_keyiterator`, but both operations raise `TypeError: cannot pickle 'builtins.dict_keyiterator' object`. Its `repr(it)` starts with `<builtins.dict_keyiterator object at` instead of `<dict_keyiterator object at`.
- Scope: This affects synthetic code that copies, pickles, or prints the internal iterator returned by `iter(rels)` for an `opc.package._Relationships` collection. Ordinary iteration, including failure when the collection changes size during iteration, is identical.
- Input class: 2, synthetic corruption.
- Owner task: T14.
- Test: `tests/test_backlog1_divergences.py::test_div_093_a_relationships_iterator_cannot_be_copied_pickled_or_shown_as_upstream`
- Status: approved by owner 2026-11-27.

## DIV-096: placeholder inheritance and introspection

- Behaviour: On CPython 3.13 at a recursion limit of 200, a synthetic placeholder whose _base_placeholder returns itself causes 64 reads of that property in python-pptx 1.0.2 and 66 in rusty_pptx when resolving inherited dimensions. Both raise RecursionError with the message "maximum recursion depth exceeded". The cycle probes report different read counts on CPython 3.12 and later and equal counts on earlier versions. A finite chain of eight XML-backed shapes without explicit dimensions also raises RecursionError with different callback counts. At limits 20, 21 and 22, python-pptx 1.0.2 reads _base_placeholder on the first four shapes in order, and rusty_pptx reads it on the first six, six and seven shapes respectively. On the same limits, when a terminal shape provides a dimension after five unsized placeholders, rusty_pptx returns that dimension and python-pptx 1.0.2 raises RecursionError. Both finite-chain findings were measured on CPython 3.12.16, 3.13.18 and 3.15.2. In rusty_pptx, PicturePlaceholder.insert_picture, _new_placeholder_pic, _get_or_add_image, _BaseSlidePlaceholder._replace_placeholder_with, _InheritsDimensions._effective_value, _inherited_value, SlidePlaceholders.__getitem__ and __iter__ are generated Python wrappers that forward to native code. Their __code__.co_filename is <string>, and inspect.getsource raises OSError. In python-pptx, the first six functions have source in shapes/placeholder.py, and the two SlidePlaceholders methods have source in shapes/shapetree.py.
- Scope: These differences affect reads of inherited dimensions on finite chains near the recursion limit, code that tracks _base_placeholder calls during finite or cyclic dimension inheritance, and code that reads the listed methods' code objects, source or file names.
- Input class: 2, synthetic corruption.
- Owner task: T20c.
- Test: `tests/test_t20c_divergences.py::test_div_096_a_cyclic_inheritance_is_cut_off_at_a_different_depth`, `tests/test_t20c_divergences.py::test_div_096_the_code_of_a_placeholder_method_is_generated[pptx]` and `tests/test_t20c_divergences.py::test_div_096_the_code_of_a_placeholder_method_is_generated[rusty_pptx]`
- Status: approved by owner 2026-12-02.
- Status note: Accepted for the first release. The owner accepts the documented callback-count differences and generated wrapper introspection differences. The lead also accepts returning the expected dimension in the measured terminating cases under the owner-delegated correctness rule.

## DIV-097: instance dictionaries of text proxies

- Behaviour: rusty_pptx stores some private attributes in native fields. After TextFrame.text = "a", vars() of the TextFrame contains _element and _txBody in rusty_pptx. python-pptx also includes _parent. For its first _Paragraph, vars() contains _element, _p and _parent in python-pptx and is empty in rusty_pptx. For its first _Run, before .hyperlink is read, vars() contains _parent and _r in python-pptx and is empty in rusty_pptx. For the run's _Hyperlink, vars() contains _parent and _rPr in python-pptx and only _rPr in rusty_pptx. For the run's Font, vars() contains _element and _rPr in both. The attributes remain readable on their respective classes in both implementations. Only vars() and the instance __dict__ differ. dir() lists these attributes in both because rusty_pptx defines them on the class.
- Scope: Code that lists the instance attributes of a text frame, paragraph, run or hyperlink.
- Input class: 2, synthetic corruption.
- Owner task: T21.
- Test: `tests/test_t21_divergences.py::test_div_097_vars_lacks_the_native_fields`
- Status: approved by owner 2026-12-02.
- Status note: The owner accepted the documented differences in vars() and __dict__ for the first release on 2026-12-02. The private attributes remain directly readable.

## DIV-098: different lone surrogate errors

- Behaviour: In python-pptx, CT_Connector.new_cxnSp and CT_Shape.new_freeform_sp raise lxml.etree.XMLSyntaxError with the message Invalid bytes in character encoding, line 1, column 1 (<string>, line 1) when text written into the new element contains a lone surrogate such as U+D800. rusty_pptx instead raises UnicodeEncodeError while encoding the text to UTF-8 before parsing, with the standard CPython message identifying the surrogate and its position and ending in surrogates not allowed. Both libraries raise before creating an element and leave any destination tree unchanged. All other behavior of these functions matches python-pptx, including rejection of invalid control characters with XMLSyntaxError and calls to an overridden __format__ on str subclasses.
- Scope: The surrogate difference affects direct constructor callers supplying text containing a lone surrogate or values whose __format__ or __str__ returns such text, and shapes.add_connector or shapes.build_freeform callers supplying number-like objects whose formatting returns such text. Ordinary calls through these public paths use numeric values and generated shape names and do not expose this difference.
- Input class: 2, synthetic corruption.
- Owner task: T19.
- Test: `tests/test_t19_divergences.py::test_div_098_a_lone_surrogate_is_a_unicode_error_not_an_xml_syntax_error`
- Status: approved by lead 2026-12-02.
- Status note: Accepted under the owner-delegated correctness rule. UnicodeEncodeError reports the actual encoding failure with the offending position. The documented failure leaves the destination tree intact.

## DIV-099: ActionSetting and Hyperlink instance dictionaries and reconstruction

- Behaviour: In python-pptx, vars() of an ActionSetting (shape.click_action) and its Hyperlink (click_action.hyperlink) contains _element, _hover and _parent. rusty_pptx stores _parent in a native field of the Subshape base class, so vars() and the instance __dict__ contain only _element and _hover. An instance rebuilt by creating a blank object with __new__ and updating its __dict__ from a copy of vars(original) therefore has no _parent in rusty_pptx, and reading its .part raises AttributeError. In python-pptx, the rebuilt instance retains _parent and .part returns the part. The _parent attribute remains readable on the original objects in both implementations; an ActionSetting's _parent is the shape. dir() lists _parent in both implementations. copy.copy gives a distinct object with the same _parent in both implementations.
- Scope: Code that lists or copies the instance attributes of an ActionSetting or Hyperlink, or rebuilds an instance from a copied instance dictionary.
- Input class: 2, synthetic corruption.
- Owner task: T29.
- Test: `tests/test_t29_divergences.py::test_div_099_vars_lacks_the_parent`, `tests/test_t29_divergences.py::test_div_099_the_parent_stays_readable` and `tests/test_t29_divergences.py::test_div_099_a_copied_dictionary_does_not_carry_the_parent`
- Status: approved by owner 2026-11-27.

## DIV-100: Deep chains of `Table.iter_cells()` iterators on CPython 3.9

- Behaviour: On CPython 3.9, python-pptx returns and rusty_pptx raises `RecursionError` in two configurations. One uses 3,000 levels wrapped in Python class iterators with a recursion limit of 10,000 or 100,000. The other uses 10,000 levels wrapped in `itertools.islice` with a limit of 100,000. rusty_pptx counts each level toward the interpreter's recursion limit to account for the corresponding generator frame. On 3.9, python-pptx's C-level iteration does not count each level the same way. In some other configurations on 3.9, deep C recursion terminates the python-pptx process with SIGSEGV, preventing comparison.
- Scope: Synthetic chains on CPython 3.9 in which each table's `iter_tcs()` returns the preceding iterator, nesting thousands of table cell iterators. On CPython 3.13, both implementations first fail at the same depth in the corresponding tests. DIV-282 covers chains without wrappers.
- Input class: 2, synthetic corruption.
- Owner task: T23.
- Test: `tests/crash/test_waivers.py::test_the_older_waivers_cover_the_pair_their_divergence_describes`
- Status: approved by lead 2026-12-02.
- Status note: Accepted under the owner-delegated correctness rule. Keep the recursion guard and the documented ordinary RecursionError outcome in the measured wrapped iterator cases. The separate direct iterator case is recorded by DIV-282.

## DIV-101: foreign cell objects and unbound table methods

- Behaviour: For _Cell.merge() with a stand-in _tc object that has a tbl attribute, python-pptx runs its TcRange steps using the attributes the object provides and raises AttributeError for the tested stand-in. rusty_pptx requires _tc to be an element of its own XML tree and raises NotImplementedError ("a cell of a foreign element cannot be merged") for _Cell.merge(). For _Cell.split() on a stand-in whose is_merge_origin is true, python-pptx raises AttributeError, while rusty_pptx raises NotImplementedError ("a cell of a foreign element cannot be split") for the foreign element. If is_merge_origin is false or unavailable, both implementations raise the same ValueError or AttributeError respectively. When _tc has no tbl attribute, both raise AttributeError. On real tables, merge and split results, errors and saved XML are identical in comparisons over every corner pair of plain, commented, ragged and pre-merged tables. Calling a table method through the class with an object that is not an instance also differs. For Table.cell(None, 0, 0), python-pptx runs the function body and raises AttributeError ("'NoneType' object has no attribute '_tbl'"). rusty_pptx raises TypeError ("descriptor 'cell' for 'Table' objects doesn't apply to a 'NoneType' object").
- Scope: Code that calls merge or split on cells wrapped around non-element stand-ins or calls table methods through the class with a non-instance as the first argument.
- Input class: 2, synthetic corruption.
- Owner task: T23.
- Test: `tests/test_t23_divergences.py::test_div_101_merge_and_split_refuse_a_cell_that_is_not_an_element_of_the_package` and `tests/test_t23_divergences.py::test_div_101_a_native_method_called_with_the_wrong_object_names_its_descriptor`
- Status: approved by owner 2026-12-02.
- Status note: Accepted for the first release. The documented merge and split differences for foreign cell stand-ins are accepted. Calling an unbound table method with a wrong receiver retains the documented native descriptor TypeError.

## DIV-102: recursion-limit thresholds differ from python-pptx in four CPython 3.14 cells

- Behaviour: Where a chain of nested objects is deeper than, or close to, the recursion limit, python-pptx and rusty_pptx both end in RecursionError at some depth, and on CPython 3.13 the first failing depth is the same for the table iterators (991), chart categories (496) and action parents (995) and differs by 3 for placeholder inheritance (DIV-096). On CPython 3.14, a 10000-deep ActionSetting parent chain at recursion limit 10000 returns in python-pptx and raises RecursionError in rusty_pptx, and the first failing depth of that chain is 1012 and 995; a 10000-deep category chain at limit 10000 returns the first read in python-pptx and raises RecursionError for all four reads in rusty_pptx; a 10000-deep placeholder chain at limit 100000 raises RecursionError in python-pptx and returns in rusty_pptx.
- Scope: Code that builds and reads object chains thousands of levels deep on CPython 3.14. The four measured cells and their exact outcome pairs are listed in tests/crash/targets.py. The waiver applies only to those cells and pairs.
- Input class: 2, synthetic corruption.
- Owner task: T13l.
- Test: `tests/crash/test_waivers.py::test_div_102_waives_exactly_the_four_measured_cells` and `tests/crash/test_waivers.py::test_div_102_never_waives_a_crash_a_hang_or_a_memory_verdict`
- Status: approved by owner 2026-11-27.

## DIV-103: import with a replaced sys module

- Behaviour: python-pptx imports normally when sys.modules['sys'] holds a module other than the interpreter's own sys (a plain module, a ModuleType subclass instance, or a module forged through ctypes) at the time of the first import. rusty_pptx raises ImportError ("rusty_pptx cannot be imported: sys.modules['sys'] is not the interpreter's own sys module") when its native module initialises under such a replacement. Its integer-text conversions follow the limit set by sys.set_int_max_str_digits, and the limit getter is taken from the interpreter's own sys module; it cannot be bound to a replacement, which would run user code under the package lock or read the limit as 0. The real sys module with its __class__ swapped, or with get_int_max_str_digits replaced before or after the import, still imports and reads the interpreter's limit.
- Scope: Code that puts a different object in sys.modules['sys'] before the first import of rusty_pptx.
- Input class: 2, synthetic corruption.
- Owner task: T11.
- Test: `tests/test_audit_wave1.py::test_div_103_importing_with_a_replaced_sys_module_is_an_import_error`
- Status: approved by owner 2026-11-27.

## DIV-104: native classes expose hidden methods their dunders forward to

- Behaviour: On every rusty_pptx native class, a dunder whose upstream definition carries a ledger signature, such as `__init__`, `__eq__`, `__ne__`, `__getitem__` or `__contains__`, is exposed as a method descriptor with its upstream name. The descriptor forwards to a hidden method named `__kit_<dunder without underscores>_<ClassName>`, for example `__kit_init_ElementProxy`, `__kit_eq_ElementProxy` or `__kit_ne_ElementProxy`. python-pptx has no such names, so `dir(cls)`, `vars(cls)` and other class attribute listings show additional names in rusty_pptx. The dunders themselves, including their signatures and error messages, behave as in python-pptx; the hidden name is rewritten to the upstream name in argument errors.
- Scope: Code that lists or compares the attributes of a rusty_pptx native class, for example with `dir()` or `vars()`, or defines an attribute with such a `__kit_` name on a subclass.
- Input class: 2, synthetic corruption.
- Owner task: T13c.
- Test: `tests/test_t13c_divergences.py::test_div_104_a_native_class_lists_the_hidden_methods_its_dunders_forward_to`
- Status: approved by owner 2026-11-27.

## DIV-125: category iterators differ in generator type and introspection

- Behaviour: In the comparison with python-pptx 1.0.2 on CPython 3.13 and macOS arm64, `iter(categories)` (via `Categories.__iter__`) and `Categories._iter_flattened_categories()` return generator objects in python-pptx and native iterator objects in rusty_pptx. In both implementations, `type(it).__name__` is `generator` and `type(it).__module__` is `builtins`; `it.__name__` and `it.__qualname__` are respectively `__iter__` and `Categories.__iter__`, or `_iter_flattened_categories` and `Categories._iter_flattened_categories`. Both provide `send`, `throw` and `close` with generator semantics: nothing runs before the first `next()`, and the next `next()` after `close()` raises `StopIteration`. Items, their order and visibility of XML edits between steps are the same.
- Scope: Code using `inspect.isgenerator(it)` or `isinstance(it, types.GeneratorType)` receives `True` in python-pptx and `False` in rusty_pptx. Code reading `gi_frame`, `gi_running`, `gi_code`, `gi_yieldfrom` or `gi_suspended` finds these attributes in python-pptx and receives `AttributeError` in rusty_pptx. The same kind of difference is registered for slide collection iterators as DIV-091 and table iterators as DIV-100.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T27b.
- Test: `tests/test_t27b_divergences.py::test_div_125_category_iterators_are_not_generator_objects`
- Status: approved by owner 2026-11-27.

## DIV-135: recursion through caller code in axis members

- Behaviour: On CPython 3.13, rusty_pptx raises RecursionError and its process exits normally in every measured cell at recursion limits 200, 1000, 10000 and 100000. python-pptx 1.0.2 also raises RecursionError, except in 34 of the 520 cells at limits 10000 and 100000, where its process dies with SIGSEGV. With direct entry, the level counts at limits 1000 and 3000 match in every measured cell except one: assigning to TickLabels.offset an object whose __class__ property assigns it to TickLabels.offset again reaches 90 levels in python-pptx 1.0.2 and 91 in rusty_pptx at limit 1000. Both raise RecursionError. At limit 3000, the counts match.
- Scope: These differences are observable by callers that recursively re-enter members of the axis classes, AxisTitle, MajorGridlines or TickLabels in pptx.chart.axis through an overriding property, a stand-in element or a value's special method. The measurements covered 52 cases, each in its own process on both libraries, entered directly or through a generator, map, itertools.islice or a subclass. The cause of the extra level was not isolated. Level counts were not measured on interpreters other than CPython 3.13. Outcomes were also compared on CPython 3.9 and 3.14.
- Input class: 2, synthetic corruption.
- Owner task: T28a.
- Test: `tests/chart/test_axis_binding.py::test_div_135_the_last_level_is_reached_once_more`
- Status: approved by owner 2026-11-27.

## DIV-136: chart axis recursion thresholds

- Behaviour: In some tested cases, rusty_pptx first raises RecursionError exactly one frame earlier or later than python-pptx 1.0.2 on CPython 3.9.25 and 3.10.22, earlier on CPython 3.11.18 and 3.14.10, and later on CPython 3.15.2. At the shallower of the two raising depths, one library raises and the other does not, and the XML left behind can differ. At shallower tested depths, outcomes and XML are identical. On CPython 3.12.16 and 3.13.18, all 198 cases are identical at every tested depth. The cause is not isolated.
- Scope: Callers of members of the axis classes, AxisTitle, MajorGridlines, and TickLabels in pptx.chart.axis can observe this difference close to Python's recursion limit on the affected interpreters. The comparison covered 198 read or write cases with child elements absent, present, or present without their own children. Each case was called 12 to 37 frames deep under a recursion limit of 40 in both libraries, comparing outcomes and the XML left behind. Recursion limits other than 40 were not measured.
- Input class: 2, synthetic corruption.
- Owner task: T28a.
- Test: `tests/chart/test_axis_binding.py::test_div_136_the_recursion_boundary_is_a_frame_apart_on_some_interpreters`
- Status: approved by owner 2026-11-27.

## DIV-140: comparison and conversion calls when adding a data label

- Behaviour: When adding a new c:dLbl through pptx.chart.datalabel.DataLabel(ser, idx), python-pptx 1.0.2 calls the index's comparison methods to check the range 0 to 4294967295 with < and > and to compare the index with the index of each existing label for placement. rusty_pptx checks the range and places the label using the integer value without calling those comparison methods. For an int subclass logging __lt__, __gt__ and __str__, DataLabel(series, idx).position = 0 on a series holding label 5 calls __lt__, __gt__, __str__, __lt__ in python-pptx and __str__ only in rusty_pptx; both write the labels in the order 3, 5. For an int subclass whose __lt__ raises RuntimeError, python-pptx raises RuntimeError and rusty_pptx adds the label. For an index registered with numbers.Integral that is not an int subclass, python-pptx calls int() once to find the label; rusty_pptx calls int() twice through DataLabel, once to find the label and once to read its value for the new element.
- Scope: These differences are observable by code that adds a new c:dLbl through the DataLabel members position, has_text_frame, text_frame or font using an index registered as or subclassing numbers.Integral with overridden comparison methods. Code that observes int() calls on a registered numbers.Integral that is not an int subclass can also observe the additional conversion. The element methods get_or_add_dLbl, get_or_add_dLbl_for_point and _insert_dLbl_in_sequence are not affected: an __lt__ that raises also raises there in rusty_pptx.
- Input class: 2, synthetic corruption.
- Owner task: T28b.
- Test: `tests/chart/test_datalabel_legend_binding.py::test_div_140_a_new_labels_index_is_not_compared`
- Status: approved by owner 2026-11-27.

## DIV-142: recursion depth through caller code

- Behaviour: In the measured cases of recursion that re-enters members of DataLabels, DataLabel or Legend through caller code, both python-pptx 1.0.2 and rusty_pptx raise RecursionError and the process exits normally at limits 200, 1000, 10000 and 100000. On CPython 3.13, at limits 1000 and 3000, rusty_pptx reaches exactly one more level than python-pptx before raising in some cases and the same number in the others. At limit 1000, a DataLabels subclass whose number_format_is_linked setter assigns number_format again reaches 199 levels in python-pptx and 200 in rusty_pptx. In the traced cases for number_format, number_format_is_linked, the index of a new label, horz_offset and legend position, python-pptx reaches the limit inside element calls made on the last level (get_or_add_child, get_child_element); those calls are native code in rusty_pptx. The cause in the other cases is not isolated.
- Scope: These differences are observable by code that counts recursion levels when an overriding property or a value's __eq__, __int__, __str__ or __float__ re-enters members of DataLabels, DataLabel or Legend. Level counts were not measured on interpreters other than CPython 3.13.
- Input class: 2, synthetic corruption.
- Owner task: T28b.
- Test: `tests/chart/test_datalabel_legend_binding.py::test_div_142_the_last_level_is_reached_once_more`
- Status: approved by owner 2026-11-27.

## DIV-145: lone-surrogate exceptions

- Behaviour: When parsing XML text for a replaced child of `c:ser` containing a lone surrogate such as U+D800, python-pptx raises `lxml.etree.XMLSyntaxError` with `Invalid bytes in character encoding, line 1, column 1 (<string>, line 1)`. This also holds when a control character precedes the surrogate in a series name. rusty_pptx raises `UnicodeEncodeError` with CPython's standard message, `'utf-8' codec can't encode character '\ud800' in position N: surrogates not allowed`, where N is the position in the fragment's XML text. Both build each replaced child as XML text and parse it, raise at the same fragment, and leave the series XML in the same partial state: earlier series complete, the failing series holding only the children inserted before the failing child, and later series untouched. The embedded workbook is unchanged in both.
- Scope: Callers of `Chart.replace_data` or `_CategorySeriesXmlRewriter`, `_XySeriesXmlRewriter` and `_BubbleSeriesXmlRewriter` in `pptx.chart.xmlwriter` can observe the exception difference with synthetic lone-surrogate input, probed through a series name, a `values_ref` and a category label. These observations were measured on CPython 3.13 on macOS arm64.
- Input class: 2, synthetic corruption.
- Owner task: T28c.
- Test: `tests/test_t28c_divergences.py::test_div_145_a_lone_surrogate_in_series_text_is_a_unicode_error`
- Status: approved by owner 2026-11-27.

## DIV-200: Font internals and text fitting

- Behaviour: In python-pptx, pptx.text.layout imports ImageFont and pptx.text.fonts defines the classes _BaseTable, _Font, _HeadTable, _NameTable, _Stream and _TableFactory. rusty_pptx creates none of these names. Its core parser reads the names in font files, and it loads fonts with its own loader. Patching those names or setting rusty_pptx.text.layout.ImageFont has no effect in rusty_pptx. _Fonts.fonts holds Pillow FreeTypeFont objects in python-pptx. In rusty_pptx it holds _FreeTypeFont objects whose only Pillow member is getbbox(text). Calling iter() on a _LineSource returns a generator in python-pptx. In rusty_pptx it returns a native iterator, so inspect.isgenerator is false. TextFitter._fits_inside_predicate and TextFitter._fits_in_width_predicate return functions in python-pptx. In rusty_pptx they return native callable objects, so inspect.isfunction is false. Before searching, python-pptx builds a list of every size from 1 to max_size and a list of every candidate line. rusty_pptx skips both lists only when _BinarySearchTree is unchanged. In that case, for plain str words it creates only the lines it probes. With max_size=10**15, it probes the largest size and raises OSError("invalid pixel size"). python-pptx cannot build the size list. On CPython 3.12 and later, if read() on a file-like font_file returns an object with __buffer__ and no __release_buffer__, python-pptx requests its buffer once with flags 0. rusty_pptx requests it twice, with flags 0 and then 284. Its extension is built for the stable ABI from Python 3.9, which does not provide the buffer's length from the first request. When a callback re-enters the size search that invoked it, both implementations reach the same number of levels at recursion limits 200 and 1000 on CPython 3.9 to 3.14, with two exceptions at limit 200. On CPython 3.9, 3.10 and 3.11, re-entry from a comparison with the width reaches 18 levels in rusty_pptx and 17 in python-pptx. On CPython 3.11, re-entry from font_file.__fspath__() reaches 12 levels in rusty_pptx and 11 in python-pptx. A search without callbacks answers at the same lowest recursion limit in both implementations.
- Scope: Code can observe these differences if it looks up or patches the listed font names, sets rusty_pptx.text.layout.ImageFont, relies on the type or members of a font in _Fonts.fonts, or inspects the line iterator or predicates. With _BinarySearchTree unchanged, the differences affect code that depends on how the search constructs its candidates or supplies a max_size too large for the size list. On CPython 3.12 and later, an object returned by read() can observe the extra request if it defines __buffer__ and has no __release_buffer__. Code that re-enters the search from a width comparison or font_file.__fspath__() can observe the depth difference at recursion limit 200 on the affected CPython versions.
- Input class: 2, synthetic corruption.
- Owner task: T22g.
- Test: `tests/test_t22g_divergences.py::test_private_names_are_not_created`, `tests/test_t22g_divergences.py::test_a_cached_font_has_getbbox_alone_of_pillows_members`, `tests/test_t22g_divergences.py::test_the_line_iterator_and_the_predicates_are_native_objects`, `tests/test_t22g_divergences.py::test_a_size_too_large_to_list_is_probed_without_the_list`, `tests/test_t22g_divergences.py::test_a_buffer_object_is_asked_for_its_buffer_a_second_time`, `tests/test_t22g_recursion.py::test_a_callback_inside_the_search_gets_as_many_laps` and `tests/test_t22g_recursion.py::test_the_lowest_limit_that_answers_is_python_pptx_s`
- Status: approved by owner 2026-11-29.

## DIV-201: fit_text font path errors under Pillow before version 13

- Behaviour: For a font_file path containing a null byte, rusty_pptx raises ValueError("embedded null byte"). For the str path "\udcff.ttf" (a surrogate-escaped byte) naming no file, rusty_pptx raises OSError("cannot open resource"). With Pillow 13, both libraries raise the same errors. With older Pillow versions (checked: 11.3.0 and 12.3.0), python-pptx raises TypeError for the null byte and UnicodeEncodeError for the surrogate-escaped path.
- Scope: The divergence affects TextFrame.fit_text and TextFitter.best_fit_font_size when comparing against python-pptx with Pillow before version 13. The affected inputs are font_file paths containing a null byte and the str path "\udcff.ttf" naming no file.
- Input class: 2, synthetic corruption.
- Owner task: T22g.
- Test: `tests/test_t22g_divergences.py::test_a_path_pillow_cannot_encode_gives_pillow_13_errors`
- Status: approved by owner 2026-11-27.

## DIV-202: fit_text recursion limits for empty text and inherited placeholder sizes

- Behaviour: When the text is empty, fit_text does nothing and rusty_pptx answers at a lower recursion limit. For a text box with an empty paragraph, python-pptx and rusty_pptx need limits of 8 and 5 on CPython 3.12 and later, and 11 and 7 before 3.12. For a paragraph with an empty run, they need 11 and 5 on CPython 3.12 and later, and 16 and 7 before 3.12. For a placeholder whose size is inherited, they need 20 and 14 on CPython 3.12 and later, 26 and 24 on CPython 3.9 and 3.10, and 25 and 29 on CPython 3.11. On CPython 3.11, for a placeholder whose size is inherited, rusty_pptx raises RecursionError at limits where python-pptx answers. These depths are used inside members called by fit_text to read the text or inherited size. They depend on the text's content and the kind of shape, and fit_text counts only the depth common to its calls. The numbers were measured by calling fit_text from a function called by a script, with the font search replaced by a fixed size.
- Scope: These differences affect fit_text calls at low recursion limits for empty text and placeholders whose size is inherited. On CPython 3.9 to 3.14, a text box with non-empty text containing a run, a line break or a field has the same lowest answering recursion limit, XML left below that limit, and number of times a FontFiles.find, margin or TextFitter callback that calls fit_text again is reached as in python-pptx.
- Input class: 2, synthetic corruption.
- Owner task: T22g.
- Test: `tests/test_t22g_recursion.py::test_depths_inside_the_members_fit_text_calls`, `tests/test_t22g_recursion.py::test_the_lowest_limit_that_answers_is_python_pptx_s` and `tests/test_t22g_recursion.py::test_a_callback_into_fit_text_gets_as_many_laps`
- Status: approved by owner 2026-11-27.

## DIV-220: Protocol implementation and runtime-check differences

- Behaviour: rusty_pptx.types replaces the Protocol import from typing_extensions with from typing import Protocol because rusty-pptx has no runtime dependencies. Each protocol's second __mro__ entry is typing.Protocol instead of typing_extensions.Protocol. Its metaclass comes from typing instead of typing_extensions. rusty_pptx.types.Protocol is typing.Protocol. On CPython 3.9 only, isinstance() against either protocol raises TypeError (Instance and class checks can only be used with @runtime_checkable protocols) in python-pptx. rusty_pptx returns False for objects without the protocol's members and True for objects with them or instances of a subclass. On CPython 3.9, issubclass() raises the same TypeError in both libraries, with one exception. After rusty_pptx's isinstance() returns False for an instance, issubclass() of that instance's class against the same protocol returns False in rusty_pptx. python-pptx still raises. From CPython 3.10, both checks raise that TypeError in both libraries. Before CPython 3.12, rusty_pptx's protocol classes lack __protocol_attrs__; python-pptx's have it. The Protocol machinery installs the standard library's private __init__, which differs from typing_extensions' version where their implementations differ.
- Scope: This affects ProvidesExtents and ProvidesPart in rusty_pptx.types, compared with pptx.types in python-pptx 1.0.2 using typing_extensions 4.16.0. The source is unchanged except for the import line. Member names, member kinds (plain read-only properties), docstrings, signatures, and the TypeError on protocol instantiation stay the same. Subclasses inherit the same properties, each returning None.
- Input class: 2, synthetic corruption.
- Owner task: T30.
- Test: `tests/test_t30_divergences.py::test_div_220_the_protocol_base_and_its_metaclass_are_typings`, `tests/test_t30_divergences.py::test_div_220_isinstance_answers_before_3_10`, `tests/test_t30_divergences.py::test_div_220_protocol_attrs_are_absent_before_3_12` and `tests/test_t30_divergences.py::test_div_220_the_module_needs_no_typing_extensions`
- Status: approved by owner 2026-11-27.

## DIV-221: Slot wrapper docstrings

- Behaviour: The affected `__len__` and `__iter__` members in `rusty_pptx` are CPython slot wrappers whose `__doc__` is "Return len(self)." and "Implement iter(self).", respectively, instead of the Python method docstring or `None` exposed by `python-pptx` 1.0.2. CPython does not allow changing a slot wrapper's `__doc__`, and the stable ABI cannot create one with different text. The slots are retained because replacement method descriptors carrying upstream's text would add a recursion level before CPython 3.12 and slow every `len()`, `bool()` and `iter()` call on these collections. Behaviour is otherwise identical; signatures are covered by DIV-088. Every other public member exposes exactly the upstream docstring on every supported CPython.
- Scope: Code that reads these members' `__doc__`, including `help()` output: `__len__` on `AdjustmentCollection`, `SlidePlaceholders`, `_BaseShapes`, `SlideLayouts`, `SlideMasters`, `Slides`, `_CellCollection`, `_ColumnCollection` and `_RowCollection`; `__iter__` on `_BaseShapes`, `SlideLayouts`, `SlideMasters`, `Slides` and `_CellCollection`.
- Input class: 2, synthetic corruption.
- Owner task: T30.
- Test: `tests/test_docstrings.py::test_div_221_a_slot_wrapper_shows_cpythons_text`
- Status: approved by owner 2026-11-27.

## DIV-261: released parts retain native data until an outermost call returns with no call holding their package

- Behaviour: For dropped parts, `python-pptx` frees their memory as soon as Python frees their objects. This covers slides read from a file, slides of `SlidePart` subclasses, notes slides, charts and their embedded workbooks, images, media, every other part kind, copies of other presentations' parts, and slides created in the session. When removing a relationship through `pop`, `drop_rel`, `load_from_xml`, or the refresh of a copy of another presentation's part cuts parts off from the package, `rusty_pptx` builds the Python object of each cut-off part that has none. From then on, each part lives as long as Python references keep it, as in `python-pptx`. `rusty_pptx` releases those Python objects at the same time: the same weak references die after the same `gc.collect()`. After the last such Python object dies, `rusty_pptx` retains the part's native data (XML tree or bytes, relationships, and name) until an outermost call into `rusty_pptx`, in any thread, returns while no running call holds the part's package. A call reaches a package by reading or changing it and holds it until the thread's outermost call returns, including while it runs a user callback. A call that reaches more than eight packages holds all packages until it returns. Calls that have only reached other packages do not delay release unless they have reached more than eight packages. With no later call, the native data remains until the package is freed. In a forked child, only calls of the forking thread still hold packages. Only memory use differs; saved files are the same. The same timing applies to a document kept alive only by elements after its package object is gone: after its last element is gone, `rusty_pptx` releases the document at a later outermost call, whereas `python-pptx` releases it immediately. It also applies to parts replaced by a private `OpcPackage._load` call on an already loaded package once nothing holds those parts.
- Scope: Code notices this memory retention when it drops parts and makes no further call into `rusty_pptx`, drops parts while a call that reached the same package is running (for example, inside a user callback run by that call), keeps calls on the same package overlapping without a gap, or runs a long call that reaches more than eight packages.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T33a.
- Test: `tests/kit/test_part_ownership.py::test_a_call_blocked_in_a_package_keeps_its_deleted_slides_until_it_returns`
- Status: approved by owner 2026-11-27.

## DIV-280: Bounded variation character-map validation

- Behaviour: FreeType validates every format 14 cmap subtable and follows every variation-selector range and mapping, even when records or selectors reuse offsets. rusty_pptx caches validation by subtable offset and permits at most 4,000,000 selector, range and mapping entries across distinct format 14 subtables per face. A subtable that exceeds the remaining budget is discarded as invalid; later format 14 subtables share the remaining budget. The ordinary selected Unicode cmap remains available when present. A crafted font with 10,000 records sharing a format 14 subtable and 100 selectors each sharing 5,000 ranges timed out after 3 seconds before this fix.
- Scope: Fonts with format 14 variation subtables whose distinct validation walks exceed the shared work budget may lose those subtables even if FreeType would accept them. Repeated encoding records at the same offset are validated only once.
- Input class: 3, crashes, hangs, resource-limit bypasses and state corruption.
- Owner task: T30b.
- Test: `tests/test_t30b_regressions_font_image.py::test_t30b_165_cmap_shared_ranges_have_bounded_work` and `cargo:rusty-pptx-core::fonts::cmap::work_budget_tests::variation_ranges_are_charged_before_their_walk`
- Status: approved by owner 2026-11-29.

## DIV-281: Optional XlsxWriter module export

- Behaviour: When XlsxWriter is installed, rusty_pptx.chart.xlsx.Workbook is the actual xlsxwriter.Workbook class, as in python-pptx. rusty_pptx has no mandatory runtime dependencies: when XlsxWriter is absent, importing rusty_pptx succeeds and its chart.xlsx module has no Workbook attribute. python-pptx requires XlsxWriter and cannot import its chart.xlsx module without it.
- Scope: Environments without XlsxWriter and code that imports the package or accesses the chart.xlsx Workbook export.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T30b.
- Test: `tests/test_t30b_regressions_font_image.py::test_t30b_219_declaration_module_star_imports_match` and `tests/test_t30b_regressions_font_image.py::test_t30b_219_package_imports_without_optional_xlsxwriter`
- Status: approved by owner 2026-11-29.

## DIV-282: guarded table iterator chain reaches recursion limit on CPython 3.9

- Behaviour: For the crash-matrix table-iterators case deep10000/direct/100000 on CPython 3.9, python-pptx returns and rusty_pptx raises RecursionError with its native stack guard active.
- Scope: Only the measured CPython 3.9 deep10000/direct/100000 table-iterators outcome pair. Crashes, hangs and memory verdicts are never waived.
- Input class: 2, synthetic corruption.
- Owner task: T30b.
- Test: `tests/crash/test_waivers.py::test_div_282_waives_only_the_measured_table_cell`
- Status: approved by lead 2026-12-02.
- Status note: Accepted under the owner-delegated correctness rule. Keep the stack guard and its documented RecursionError for the single measured direct iterator case. The exception applies solely to the documented outcome pair.

## DIV-283: category hierarchy expansion has memory bounds

- Behaviour: During hierarchical category expansion, rusty-pptx allows up to 1,048,576 distinct references. The limit for repeated references is 65,536 for branching hierarchies and 1,048,576 for linear chains. The recursion guard can trigger earlier. python-pptx has no equivalent expansion limits. For a hostile or cyclic user-created hierarchy, rusty-pptx may raise MemoryError where python-pptx would behave differently.
- Scope: Expansion of user-created hierarchical chart data categories.
- Input class: 2, synthetic corruption.
- Owner task: T30b.
- Test: `tests/test_t30b_regressions_chart_kit.py::test_t30b_083_cyclic_category_expansion_is_bounded`
- Status: approved by lead 2026-12-02.
- Status note: Accepted under the owner-delegated correctness rule. Preserve the documented expansion bounds so category processing has a finite resource limit and reports MemoryError when the limit is reached.

## DIV-284: Native calls require 64 KiB of remaining C stack

- Behaviour: Every native entry point in rusty_pptx raises RecursionError if less than 64 KiB of C stack remains, so CPython has room to build and unwind the exception. python-pptx runs on any thread stack CPython accepts, down to 32 KiB. On Linux x86-64 with glibc, rusty_pptx calls raised RecursionError for requested stack sizes up to 68 KiB and succeeded at 72 KiB and above. On macOS, a 64 KiB request yielded a 76 KiB stack and calls succeeded.
- Scope: Native calls on threads started after threading.stack_size() requests 64 KiB or less, or up to 68 KiB in the Linux x86-64 glibc tests.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T30.
- Test: `tests/test_t17_regressions.py::test_max_shape_id_deep_tree_small_thread_stack`
- Status: owner approval pending (due by T35).
- Status note: Pending approval. The 64 KiB reserve is kept: a RecursionError on a tiny thread is safe, a C stack overflow is a crash.

## DIV-285: Converting shape adjustments to a list can raise RecursionError two levels earlier

- Behaviour: On CPython 3.9.25 and 3.11.18, the deepest call level at which list(shape.adjustments) succeeded was 85 in python-pptx and 83 in rusty_pptx. On CPython 3.9.25, an explicit shape.adjustments.__len__() call succeeded through level 85 in python-pptx and level 84 in rusty_pptx.
- Scope: list() or other iteration of an AdjustmentCollection within two levels of the recursion limit on CPython 3.9 through 3.11, with 3.10 unmeasured.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T30.
- Test: `tests/test_t30d_classes.py::test_len_bool_and_iteration_recurse_as_deep_as_upstreams`
- Status: owner approval pending (due by T35).
- Status note: Pending approval. One attempt at the per-form cost (native_upstream on __getitem__) gave 84, not 85, and moves CPython 3.10 and 3.11 with it, so the difference is recorded.

## DIV-286: Follow-on XML diagnostics without lxml

- Behaviour: For the truncated start tag `<r a`, python-pptx raises XMLSyntaxError with three error log entries (codes 41, 65 and 73). Without lxml installed, rusty_pptx raises XMLSyntaxError and records the first entry, code 41 at line 1, column 5. The native parser stops on that error. libxml2 continues parsing the malformed start tag to report two more diagnostics.
- Scope: The native XMLSyntaxError fallback when lxml is unavailable. The demonstrated difference is the follow-on error log entries for a truncated start tag with an incomplete attribute.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T30.
- Test: `tests/test_elemspeed_residuals.py::test_div_286_fallback_omits_follow_on_syntax_diagnostics`
- Status: owner approval pending (due by T35).

## DIV-287: Namespace prefixes after cross-document slice assignment

- Behaviour: Moving a child with an inherited prefix via slice assignment can retain that prefix in rusty_pptx where python-pptx generates a fresh one. For a child using source a=src and a destination using a=dst, the child prefix and the next generated destination prefix are a and ns0 in rusty_pptx, versus ns0 and ns1 in python-pptx. When both documents share the same default namespace, both children keep the default prefix, but the next generated destination prefix is ns1 in rusty_pptx and ns0 in python-pptx.
- Scope: Cross-document element slice assignment of a subtree that uses an inherited namespace declaration. The demonstrated changes affect prefixes and their allocation order. Expanded names and the moved wrapper's identity match.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T30.
- Test: `tests/xml/test_tree_differential.py::test_divergence_cross_arena_slice_namespace[prefix-conflict]` and `tests/xml/test_tree_differential.py::test_divergence_cross_arena_slice_namespace[shared-default]`
- Status: owner approval pending (due by T35).

## DIV-288: Rejected AutoShapeType identifiers and the private instance cache

- Behaviour: For distinct invalid AutoShapeType identifiers, both libraries raise KeyError. python-pptx 1.0.2 adds each rejected identifier to the private _instances cache. rusty_pptx adds only instances whose initialization succeeded, so repeated failed construction cannot grow that cache.
- Scope: The size and membership of AutoShapeType._instances after rejected identifiers. Successfully initialized instances still reuse their cached identities.
- Input class: 2, synthetic corruption.
- Owner task: T30.
- Test: `tests/test_t30b_regressions_chart_kit.py::test_t30b_068_rejected_autoshape_ids_are_not_cached`
- Status: owner approval pending (due by T35).

## DIV-289: Encoding mismatch warning without lxml

- Behaviour: A UTF-8 BOM followed by an ISO-8859-1 declaration and an ASCII root parses successfully in both libraries. The next XMLSyntaxError in python-pptx carries WAR_ENCODING_MISMATCH before its fatal diagnostic. The native fallback records only the fatal diagnostic.
- Scope: The later error log for the measured BOM and declaration mismatch when lxml is unavailable.
- Input class: 2, synthetic corruption.
- Owner task: T30.
- Test: `tests/test_elemspeed_residuals.py::test_fallback_diagnostic_differences_are_measured_against_lxml[encoding]`
- Status: owner approval pending (due by T35).

## DIV-290: Repeated DTD attribute warning without lxml

- Behaviour: A DTD that repeats an implied CDATA attribute declaration parses successfully in both libraries. The next XMLSyntaxError in python-pptx carries DTD_ATTRIBUTE_REDEFINED before its fatal diagnostic. The native fallback records only the fatal diagnostic.
- Scope: The later error log for the measured duplicate DTD attribute declaration when lxml is unavailable.
- Input class: 2, synthetic corruption.
- Owner task: T30.
- Test: `tests/test_elemspeed_residuals.py::test_fallback_diagnostic_differences_are_measured_against_lxml[attribute]`
- Status: owner approval pending (due by T35).

## DIV-291: Repeated DTD element diagnostic without lxml

- Behaviour: A DTD that repeats an EMPTY element declaration raises XMLSyntaxError in both libraries. The reference error log records DTD_ELEM_REDEFINED and the native fallback records ERR_INTERNAL_ERROR at the same location. That entry also precedes the fatal diagnostic in the next parse error.
- Scope: The immediate and later error log for the measured duplicate DTD element declaration when lxml is unavailable.
- Input class: 2, synthetic corruption.
- Owner task: T30.
- Test: `tests/test_elemspeed_residuals.py::test_fallback_diagnostic_differences_are_measured_against_lxml[element]`
- Status: owner approval pending (due by T35).

## DIV-292: QName attribute value with a matching default namespace

- Behaviour: On macOS arm64 with lxml 6.1.3 and libxml2 2.14.6, setting the QName key {urn:a}k to the QName value {urn:a}v on <r xmlns="urn:a"/> terminated python-pptx 1.0.2 with SIGSEGV on CPython 3.9 and 3.13. rusty_pptx declares a nonempty prefix and stores the lexical value ns0:v.
- Scope: The measured QName attribute write when the namespace of the key and value has only a default declaration on the receiver.
- Input class: 3, crashes, hangs, resource-limit bypasses and state corruption.
- Owner task: T30.
- Test: `tests/test_elemspeed_residuals.py::test_qname_attribute_value_using_a_default_namespace_is_safe`
- Status: owner approval pending (due by T35).

## DIV-293: Registered slide master loader's returned part metadata

- Behaviour: When a registered SlideMasterPart subclass's load method returns a valid master with part name /renamed.xml and content type application/x-changed, python-pptx 1.0.2 exposes both returned values. rusty_pptx exposes the original archive part name and content type. Both expose the registered subclass instance.
- Scope: Opening a presentation with a registered SlideMasterPart loader that changes the returned part metadata.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T14.
- Test: `tests/test_divergences.py::test_registered_slide_master_loader_returned_metadata`
- Status: owner approval pending (due by T35).

## DIV-294: Source introspection of Category.leaf_count

- Behaviour: inspect.getsource(Category.leaf_count.fget) returns the property getter from chart/data.py in python-pptx 1.0.2. The generated getter in rusty_pptx was compiled as <string>, and the same call raises OSError: could not get source code.
- Scope: Python source introspection for the chart data Category.leaf_count property getter.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T25.
- Test: `tests/test_divergences.py::test_category_leaf_count_getter_source`
- Status: owner approval pending (due by T35).

## DIV-295: Recursive chart replacement callback depth on CPython 3.9 and 3.10

- Behaviour: On CPython 3.9.25 and 3.10.22 on macOS arm64, both libraries raise RecursionError when an overridden xlsx_blob getter re-enters Chart.replace_data. At recursion limits 200 and 202, the getter runs 93 and 94 times in python-pptx 1.0.2 and 94 and 95 times in rusty_pptx. At limit 201 it runs 94 times in both. The cause of the one-callback difference has not been isolated.
- Scope: The recursive xlsx_blob getter in the linked fixture, at limits 200, 201 and 202. On CPython 3.11.18, 3.12.16 and 3.13.18 on macOS arm64 the same fixture agreed at all three limits.
- Input class: 2, synthetic corruption.
- Owner task: T30b.
- Test: `tests/test_t30b_regressions_chart_kit.py::test_t30b_300_replace_data_reentry_depth_matches_python_pptx`
- Status: owner approval pending (due by T35).

## DIV-296: Table cell generator frame exposes its guarded source before CPython 3.12

- Behaviour: On CPython 3.9.25, 3.10.22 and 3.11.18 on macOS arm64, Table.iter_cells() returns a Python generator in both libraries. Its frame local .0 is a generator in python-pptx 1.0.2 and a _GuardedTableSource in rusty_pptx. The native source enters the stack guard before stepping the underlying iterator. On CPython 3.12.16 and 3.13.18, both sources are generators. In the one-cell fixture on all five interpreters, both frames expose the table as self before and after the first yield, and expose the underlying cell element as tc after the first yield.
- Scope: Code inspecting Table.iter_cells().gi_frame.f_locals['.0'] on CPython 3.9 through 3.11. The stack guard's separate deep-chain outcome on CPython 3.9 is recorded in DIV-282.
- Input class: 2, synthetic corruption.
- Owner task: T30b.
- Test: `tests/test_ck29_table_generator.py::test_table_iter_cells_frame_source`
- Status: owner approval pending (due by T35).

## DIV-297: Legacy re-entrant chart writer callback depth at recursion limit 1000

- Behaviour: On macOS arm64, both libraries raise RecursionError in all 16 measured cases on each of CPython 3.9.25, 3.10.22 and 3.11.18. At recursion limit 1000, the direct callbacks reach depth 76 in python-pptx 1.0.2 and 83 in rusty_pptx. Through a generator, map or islice, chart category callbacks reach 66 and 71 on 3.9 and 3.10, and 70 and 76 on 3.11. The formatting callbacks through those intermediaries reach 66 and 76 on 3.9 and 3.10, and 70 and 76 on 3.11.
- Scope: The measured chart data categories getter re-entering xml_bytes for COLUMN_CLUSTERED, PIE and XY_SCATTER, and the measured __format__ re-entering add_chart, each at recursion limit 1000. The bounded grid in the linked file pins both callback counts in every measured case.
- Input class: 2, synthetic corruption.
- Owner task: T26b.
- Test: `tests/test_t26b_recursion.py::test_legacy_direct_pie_callback_depth`
- Status: owner approval pending (due by T35).

## DIV-298: CPython 3.12 placeholder inheritance C-recursion boundary

- Behaviour: On CPython 3.12.16 on macOS arm64 at recursion limit 100000, rusty_pptx raises RecursionError for the measured 4993-, 4994- and 4995-link placeholder chains. python-pptx 1.0.2 returns None in those three cases. At 4992 links both return None, and at 4996 links both raise RecursionError.
- Scope: The linked synthetic chain of XML-backed shapes without explicit dimensions, on CPython 3.12.16 on macOS arm64 at recursion limit 100000.
- Input class: 2, synthetic corruption.
- Owner task: T20c.
- Test: `tests/test_recursion_py312.py::test_div_298_placeholder_c_recursion_boundary`
- Status: owner approval pending (due by T35).

## DIV-299: re-entrant package reload exposes an uninitialized eager part

- Behaviour: In the linked test, a finalizer on the outgoing office-document relationship walks the package as it reloads. python-pptx 1.0.2 has no reachable theme during that walk and returns the constructed custom theme after reload. rusty_pptx exposes a theme wrapper without the constructor's marker during the finalizer and continues to return that wrapper without the marker after reload.
- Scope: A private OpcPackage._load call on an already loaded package that registers a custom theme part and traverses the relationship graph from a finalizer on the outgoing relationship.
- Input class: 2, synthetic corruption.
- Owner task: T30f.
- Test: `tests/test_divergences.py::test_div_299_reload_exposes_eager_part_before_registration`
- Status: owner approval pending (due by T35).

## DIV-300: eager part loader reads an earlier part before its XML home is published

- Behaviour: In the linked two-slide reload, a custom loader saves the first slide's element and reads its XML during the second loader call. python-pptx 1.0.2 reads the XML and finishes the reload. rusty_pptx waits for the captured element's new home and raises RuntimeError: timed out while an element was moving. On macOS arm64 with CPython 3.13.18, the measured reloads took 0.001 seconds and 30.001 seconds respectively.
- Scope: A private OpcPackage._load call on a loaded package with multiple custom eager slide parts, where a later loader serializes an element captured by an earlier loader in the same reload.
- Input class: 2, synthetic corruption.
- Owner task: T30f.
- Test: `tests/test_divergences.py::test_div_300_later_eager_loader_reads_an_element_captured_during_reload`
- Status: owner approval pending (due by T35).

## DIV-301: Class-form XML method receiver errors

- Behaviour: Calling CT_SlideIdList.add_sldId(None, 'rId1') raises AttributeError naming _add_sldId in python-pptx. It raises TypeError about a str where an _Element is required in rusty_pptx.
- Scope: A class-form call of the hand-written slide ID list method with an explicit None receiver.
- Input class: 2, synthetic corruption.
- Owner task: T14.
- Test: `tests/test_fix6_residuals.py::test_unbound_hand_method_reports_a_different_receiver_error`
- Status: owner approval pending (due by T35).

## DIV-302: Wrapper identity while a textbox moves between presentations

- Behaviour: With adoption paused before the wrapper registry is updated, a reader of the destination gets a second wrapper. An unchanged textbox yields a second CT_Shape. A textbox renamed to p:pic yields a CT_Picture. The second wrapper lacks Python instance attributes attached to the original. Reads after the update return the original CT_Shape in rusty_pptx. The python-pptx control reads after adoption and returns the original wrapper with its instance attributes.
- Scope: A destination read during the interval between moving the XML node and updating the Python wrapper registry. The candidate test forces it with the moved hook and performs the destination read on a second thread. Renaming the textbox is optional.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T14.
- Test: `tests/xml/test_fix6_wrapper_gap.py::test_adoption_gap_exposes_a_second_wrapper_to_another_thread[stock]` and `tests/xml/test_fix6_wrapper_gap.py::test_adoption_gap_exposes_a_second_wrapper_to_another_thread[renamed]`
- Status: owner approval pending (due by T35).

## DIV-303: Partial fit_text updates with a replacement fitter at the CPython 3.11 recursion boundary

- Behaviour: At a recursion limit of 15, with the replacement fitter returning 12, python-pptx raises RecursionError before changing the textbox. rusty_pptx raises RecursionError after enabling word wrap, turning auto-fit off and creating a run font element. Both succeed at limit 16.
- Scope: The measured module-scope call on CPython 3.11.18, macOS arm64, after warming up fit_text with the unmodified fitter.
- Input class: 2, synthetic corruption.
- Owner task: T22g.
- Test: `tests/test_fix6_residuals.py::test_module_scope_stub_fitter_leaves_partial_xml_on_311`
- Status: owner approval pending (due by T35).

## DIV-304: Chart category generator locals during callback reentry

- Behaviour: When a sub_categories getter calls next() on the running Categories.levels iterator, both implementations raise ValueError with 'generator already executing' and can continue the outer iteration if the callback handles it. The generator frame exposes levels and self in python-pptx and .0 in rusty_pptx.
- Scope: Code that inspects the running Categories.levels generator frame from a replacement category getter, measured on CPython 3.9.25 and 3.13.18.
- Input class: 2, synthetic corruption.
- Owner task: T26b.
- Test: `tests/test_fix6_residuals.py::test_chart_levels_reentry_exposes_different_frame_locals`
- Status: owner approval pending (due by T35).

## DIV-305: Attribute reads by the bar chart XML writer

- Behaviour: For a clustered bar chart with one series, python-pptx reads _chart_type five times and _chart_data twice while rendering, in the order pinned by the test. rusty_pptx reads _chart_type and _chart_data once each.
- Scope: Reading the XML of a clustered bar chart writer whose class has a replacement __getattribute__ that records its private attribute reads.
- Input class: 2, synthetic corruption.
- Owner task: T26b.
- Test: `tests/test_fix6_residuals.py::test_bar_writer_reads_replaced_attributes_in_a_different_order`
- Status: owner approval pending (due by T35).

## DIV-306: Reentry depth while validating marker size

- Behaviour: Both implementations raise RecursionError when an int subclass comparison re-enters the marker size setter. rusty_pptx reaches more calls to the comparison than python-pptx.
- Scope: The measured Marker.size comparison callback on CPython 3.9.25 and 3.13.18 at recursion limits of 100 and 200.
- Input class: 2, synthetic corruption.
- Owner task: T27c.
- Test: `tests/test_fix6_residuals.py::test_marker_size_reentry_reaches_more_callbacks`
- Status: owner approval pending (due by T35).

## DIV-307: Replaced sibling calls on chart axis elements

- Behaviour: Reading defRPr from a value-axis element calls its replaced get_or_add_txPr method in python-pptx and propagates the replacement's RuntimeError. rusty_pptx returns a CT_TextCharacterProperties without calling the replacement.
- Scope: A replacement assigned to the value-axis instance before reading defRPr, measured on CPython 3.9.25 and 3.13.18.
- Input class: 2, synthetic corruption.
- Owner task: T28a.
- Test: `tests/test_fix6_residuals.py::test_axis_element_ignores_replaced_sibling_method`
- Status: owner approval pending (due by T35).

## DIV-308: Module-level replacements for chart builtins

- Behaviour: For the tested Chart operations, python-pptx calls bool, len and ValueError from the chart module when they are replaced there. rusty_pptx uses native truth testing and sequence length and raises the builtin ValueError.
- Scope: Replacing bool before setting has_legend, len before reading value_axis, or ValueError before reading a missing category_axis.
- Input class: 2, synthetic corruption.
- Owner task: T28c.
- Test: `tests/test_fix6_residuals.py::test_chart_members_ignore_replaced_module_builtins`
- Status: owner approval pending (due by T35).

## DIV-309: Shape rotation recursion error text on CPython 3.9 and 3.11

- Behaviour: With the recursion limit set to 64 and a recursive reader accessing a stock textbox's rotation at depth zero, both libraries first raise RecursionError at reader depth 55. At depth 57 python-pptx adds 'while calling a Python object' and rusty_pptx uses the bare message. At depth 61 rusty_pptx adds the suffix and python-pptx uses the bare message.
- Scope: The rotation getter near the shared recursion counter's limit. The textbox diagnostic cells were measured on macOS arm64 with CPython 3.9.25 and 3.11.18.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T17.
- Test: `tests/test_t17_regressions.py::test_stock_shape_rotation_reaches_the_oracle_recursion_boundary`
- Status: owner approval pending (due by T35).

## DIV-310: ZIP writes can cross different sink rejection thresholds

- Behaviour: With the seeded 180,000-byte regular part and system zlib 1.2.12 on macOS arm64, python-pptx issues a 163,980-byte write. The largest rusty_pptx write is 163,886 bytes. A file-like sink that raises OSError on a 163,980-byte write leaves a partial archive with python-pptx. rusty_pptx completes the save.
- Scope: File-like destinations that reject writes based on the length of a compressed ZIP chunk. The underlying compression difference is described in DIV-052.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T12.
- Test: `tests/test_fix7_residuals.py::test_rejecting_a_deflate_chunk_can_change_the_partial_archive`
- Status: owner approval pending (due by T35).

## DIV-311: Pickling relationship collections after materializing their state

- Behaviour: A protocol 4 pickle round-trip of an empty _Relationships collection after len() has accessed its state preserves the empty collection on python-pptx. The same round-trip also preserves an external relationship in the populated case. rusty_pptx raises PicklingError naming _RelationshipsState in both cases. Before len() on a fresh instance, vars() shows only _base_uri on both libraries. After len(), python-pptx exposes _rels and rusty_pptx exposes _kit_state alongside _base_uri.
- Scope: Pickling or inspecting the instance dictionary of an accessed empty or populated standalone opc.package._Relationships object.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T12.
- Test: `tests/test_fix7_residuals.py::test_accessed_relationship_state_is_not_picklable` and `tests/test_fix7_residuals.py::test_div_311_records_the_materialized_relationship_dictionary`
- Status: owner approval pending (due by T35).

## DIV-312: AutoShapeType initialization on a foreign receiver

- Behaviour: AutoShapeType.__init__ called with a SimpleNamespace receiver and RECTANGLE stores the shape identifier, basename and loaded flag on python-pptx. The rusty_pptx native descriptor raises TypeError at receiver validation.
- Scope: Direct calls to AutoShapeType.__init__ with a foreign receiver.
- Input class: 2, synthetic corruption.
- Owner task: T17.
- Test: `tests/test_fix7_residuals.py::test_autoshape_initializer_rejects_a_foreign_receiver`
- Status: owner approval pending (due by T35).

## DIV-313: Category chart rewriter depth inside workbook reference generation

- Behaviour: At recursion limit 400 on CPython 3.13, a workbook writer's _series_col_letter callback under its original values_ref method can enter three additional Python calls in rusty_pptx through Chart.replace_data and two additional calls through _CategorySeriesXmlRewriter.replace_series_data. The measured pairs agree on CPython 3.9.
- Scope: Category chart rewrites that observe the recursion budget inside the workbook writer while resolving the series values reference.
- Input class: 2, synthetic corruption.
- Owner task: T28.
- Test: `tests/test_fix7_residuals.py::test_chart_rewriter_depth_inside_the_workbook_writer`
- Status: owner approval pending (due by T35).

## DIV-314: Methods and instance metadata exposed by unregistered XML elements

- Behaviour: An unregistered element in python-pptx exposes makeelement, iterdescendants, itersiblings, sourceline, base, getchildren, getiterator and cssselect. rusty_pptx omits those members. For <r><c/></r>, python-pptx getchildren() returns c and getiterator() yields r then c. The python-pptx cssselect method requires the optional cssselect package. An unregistered rusty_pptx element also has an instance dictionary and supports weak references. The python-pptx element has neither.
- Scope: Introspection, weak references and the listed lxml methods and properties on a plain unregistered element returned by parse_xml.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T14.
- Test: `tests/test_fix7_residuals.py::test_unregistered_xml_element_surface`
- Status: owner approval pending (due by T35).

## DIV-315: Replacing the part factory table during package loading

- Behaviour: The first part's custom load method replaces PartFactory.part_type_for and registers LaterPart for the second member's content type. python-pptx then constructs a LaterPart. rusty_pptx has already classified the second member and constructs a Part.
- Scope: An eager part loader that replaces the factory table while a package with more parts is opening.
- Input class: 2, synthetic corruption.
- Owner task: T30f.
- Test: `tests/test_fix7_residuals.py::test_eager_loader_does_not_refresh_a_replaced_factory_table`
- Status: owner approval pending (due by T35).

## DIV-316: Class-level descriptors on registered core properties elements

- Behaviour: CT_CoreProperties.title_text, modified_datetime and revision_number are Python property descriptors in python-pptx. rusty_pptx exposes its _HandProperty descriptor for each of those class attributes.
- Scope: Class-level descriptor introspection of the three named CT_CoreProperties members.
- Input class: 2, synthetic corruption.
- Owner task: T15.
- Test: `tests/test_fix7_residuals.py::test_registered_core_properties_use_native_descriptors`
- Status: owner approval pending (due by T35).

## DIV-317: Native allocation bases in the color and fill class MRO

- Behaviour: The python-pptx _SRgbColor and _SolidFill method resolution orders go through _Color and _Fill directly to object. The rusty_pptx orders also include _ColorBase and _FillBase respectively.
- Scope: Introspection of type ancestry for the named color and fill classes.
- Input class: 2, synthetic corruption.
- Owner task: T18.
- Test: `tests/test_fix7_residuals.py::test_color_and_fill_have_visible_native_allocation_bases`
- Status: owner approval pending (due by T35).

## DIV-318: Recursion budget during category-label conversion

- Behaviour: At recursion limit 400 a custom category label's __str__ callback has room for three more recursive Python calls in rusty_pptx for flat category XML on CPython 3.9 and 3.13. In the two-level category case the measured difference is three on CPython 3.9 and four on CPython 3.13.
- Scope: A category chart XML writer that calls the label's custom __str__ for flat or multilevel category data.
- Input class: 2, synthetic corruption.
- Owner task: T26.
- Test: `tests/test_fix7_residuals.py::test_label_conversion_observes_more_recursion_room`
- Status: owner approval pending (due by T35).

## DIV-319: A metaclass supplies a bytearray during eager part loading

- Behaviour: The registered part's metaclass assigns bytearray(b'changed') to part.blob during construction. python-pptx retains the bytearray when opening finishes. rusty_pptx exposes bytes with the same contents.
- Scope: Opening a package with a registered eager part whose metaclass assigns a bytearray to blob.
- Input class: 2, synthetic corruption.
- Owner task: T30f.
- Test: `tests/test_fix7_residuals.py::test_eager_loader_publishes_a_metaclass_bytearray_as_bytes`
- Status: owner approval pending (due by T35).

## DIV-320: Keyword comparison replay after a slide factory raises TypeError

- Behaviour: When Slides.add_slide receives slide_layout as a str-subclass keyword and the layout's part property raises TypeError, both implementations execute the property exactly once. python-pptx compares the keyword to self and slide_layout once each and returns the original exception. rusty_pptx repeats both comparisons while checking whether the call bound successfully. With stable keyword equality it preserves the original exception. If the keyword matches slide_layout on the first binding only, rusty_pptx replaces the body exception with an unexpected-keyword TypeError naming slide_layout.
- Scope: A str-subclass keyword with an observable equality method, supplied to Slides.add_slide when the slide factory raises TypeError.
- Input class: 2, synthetic corruption.
- Owner task: T16.
- Test: `tests/test_fix8_residuals.py::test_body_type_error_replays_keyword_comparison` and `tests/test_fix8_residuals.py::test_stateful_keyword_replay_replaces_the_body_type_error`
- Status: owner approval pending (due by T35).

## DIV-321: Introspection of the generated paragraph insertion method

- Behaviour: inspect.isfunction(CT_TextParagraph._insert_r) is true in python-pptx and false in rusty_pptx. rusty_pptx supplies a callable native descriptor.
- Scope: Class-level introspection of CT_TextParagraph._insert_r.
- Input class: 2, synthetic corruption.
- Owner task: T14.
- Test: `tests/test_fix8_residuals.py::test_generated_element_method_is_a_native_callable`
- Status: owner approval pending (due by T35).

## DIV-322: Tag string identity across registered run elements

- Behaviour: Two a:r children of a parsed a:p return equal tag strings. A repeated read on either child returns the same string object in both implementations. The two children share that string object in rusty_pptx and hold distinct string objects in python-pptx.
- Scope: Code comparing the tag string of one parsed run element with the tag string of another by object identity.
- Input class: 1, supported input and ordinary public failures.
- Owner task: T14.
- Test: `tests/test_fix8_residuals.py::test_distinct_registered_elements_share_tag_objects`
- Status: owner approval pending (due by T35).

## DIV-323: Namespace reconciliation at a split UTF-8 prefix boundary

- Behaviour: A direct libxml2 2.14.6 tree-copy probe recorded by the T30b XML review used the namespace prefix abc followed by ten é characters. When generating a replacement prefix, libxml2 retained twenty bytes from the base, ending in 0xC3. The Rust XML model keeps a valid UTF-8 string and rounds the base down to nineteen bytes.
- Scope: Prefix reconciliation when the twenty-byte base limit falls inside a UTF-8 code point. Evidence for the reference is from the direct libxml2 API.
- Input class: 2, synthetic corruption.
- Owner task: T14.
- Test: pending (owner T14) Public lxml reproduction of the direct libxml2 tree-copy result.
- Status: owner approval pending (due by T35).

## DIV-324: OLE callback recursion error wording on CPython 3.9

- Behaviour: python-pptx 1.0.2 reports "maximum recursion depth exceeded while calling a Python object". rusty_pptx reports "maximum recursion depth exceeded". Both raise RecursionError after 38 calls to the OLE parent's part property.
- Scope: The direct re-entrant OLE blob getter probe at recursion limit 200 on CPython 3.9.25, macOS arm64. The packed native XML read checks recursion room without running the individual calls that supply CPython's message suffix.
- Input class: 2, synthetic corruption.
- Owner task: T24.
- Test: `tests/test_t24_recursion.py::test_ole_part_recursion_diagnostic`
- Status: owner approval pending (due by T35).

## DIV-325: Pillow's malformed-image diagnostic on stderr

- Behaviour: The pinned python-pptx oracle emits one Pillow UserWarning about corrupt EXIF data in the existing malformed-image scenario. rusty_pptx produces empty stderr. The measured warning originates at line 950 of Pillow 11.3.0 and line 982 of Pillow 13.0.0.
- Scope: The complete oracle stderr is one of the two measured warning strings for scn_bad_and_unsupported_images and the candidate stderr is empty. The harness compares all other stderr and outcomes normally.
- Input class: 2, synthetic corruption.
- Owner task: T20a.
- Test: `tests/oracle/scenarios/test_parts_image.py::scn_bad_and_unsupported_images`, `tests/oracle/test_harness.py::test_div_325_compares_equal_for_the_measured_warning` and `tests/oracle/test_harness.py::test_div_325_keeps_other_warning_differences`
- Status: FIX10 landing follow-up authorizes accepting this exact recorded warning pair by owner 2026-12-07.
