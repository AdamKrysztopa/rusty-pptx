//! The public Rust API: build a deck from the default template, and the chart pipeline (write a
//! chart from a data source, attach it to a slide, save, reopen, replace its series data).
//! `docs/compatibility.md`, "Rust API at 1.0", lists what a caller cannot do here.

use std::io::Write;
use std::path::Path;

use rusty_pptx_core::chart::axis::AxisKind;
use rusty_pptx_core::chart::category::{Categories, Flat};
use rusty_pptx_core::chart::chart::Chart;
use rusty_pptx_core::chart::data::{Attr, ChartSource, Escape, Obj, Text, escape};
use rusty_pptx_core::chart::part::add_chart_part;
use rusty_pptx_core::chart::rewriter::replace_series_data;
use rusty_pptx_core::chart::workbook::xlsx_part;
use rusty_pptx_core::chart::xmlwriter::{WriterKind, write, writer_kind};
use rusty_pptx_core::enums::{ProgId, XlChartType};
use rusty_pptx_core::error::{Error, Result};
use rusty_pptx_core::media::Video;
use rusty_pptx_core::opc::constants::{ct, rt};
use rusty_pptx_core::opc::{Owner, PackUri, Package, PartBody, PartId, PartKind};
use rusty_pptx_core::oxml::schema_generated::ct_presentation;
use rusty_pptx_core::shapes::movie::{Geometry, add_movie};
use rusty_pptx_core::shapes::ole::{OleObject, add_ole_object};
use rusty_pptx_core::xml::{Document, NodeId};
use rusty_pptx_core::{shapes, slide, text};

const COLUMN_CLUSTERED: i64 = 51;

#[derive(Clone)]
enum Node {
    Root,
    Series(usize),
    Cats,
    Category(usize),
    Str(String),
    Int(i64),
    Bool(bool),
    Values(Vec<String>),
    Value(String),
    Iter(Vec<Node>, usize),
}

/// A category chart of text values: `categories` and `(name, values)` series.
struct Table {
    categories: Vec<&'static str>,
    series: Vec<(&'static str, Vec<&'static str>)>,
    nodes: Vec<Node>,
    series_xml_frames: Vec<bool>,
}

impl Table {
    fn new(categories: Vec<&'static str>, series: Vec<(&'static str, Vec<&'static str>)>) -> Self {
        Table {
            categories,
            series,
            nodes: vec![Node::Root],
            series_xml_frames: Vec::new(),
        }
    }

    fn push(&mut self, n: Node) -> Obj {
        self.nodes.push(n);
        Obj(self.nodes.len() as u32 - 1)
    }
}

impl ChartSource for Table {
    fn series_xml_frame(&mut self, enter: bool) {
        self.series_xml_frames.push(enter);
    }

    fn root(&self) -> Obj {
        Obj(0)
    }

    fn attr(&mut self, owner: Obj, attr: Attr) -> Result<Obj> {
        let owner = self.nodes[owner.0 as usize].clone();
        let n = match (owner, attr) {
            (Node::Root, Attr::ChartDataCategories) | (Node::Series(_), Attr::SeriesCategories) => {
                Node::Cats
            }
            (Node::Cats, Attr::CategoriesAreDates | Attr::CategoriesAreNumeric) => {
                Node::Bool(false)
            }
            (Node::Cats, Attr::CategoriesDepth) => Node::Int(1),
            (Node::Cats, Attr::CategoriesLeafCount) => Node::Int(self.categories.len() as i64),
            (Node::Cats, Attr::CategoriesNumberFormat) => Node::Str("General".into()),
            (Node::Category(i), Attr::CategoryLabel) => Node::Str(self.categories[i].into()),
            (Node::Series(i), Attr::SeriesIndex) => Node::Int(i as i64),
            (Node::Series(i), Attr::SeriesName) => Node::Str(self.series[i].0.into()),
            (Node::Series(i), Attr::SeriesNameRef) => {
                Node::Str(format!("Sheet1!${}$1", (b'B' + i as u8) as char))
            }
            (Node::Series(_), Attr::SeriesCategoriesRef) => {
                Node::Str(format!("Sheet1!$A$2:$A${}", self.categories.len() + 1))
            }
            (Node::Series(i), Attr::SeriesValuesRef) => {
                let col = (b'B' + i as u8) as char;
                Node::Str(format!(
                    "Sheet1!${col}$2:${col}${}",
                    self.categories.len() + 1
                ))
            }
            (Node::Series(_), Attr::SeriesNumberFormat) => Node::Str("General".into()),
            (Node::Series(i), Attr::SeriesValues) => {
                Node::Values(self.series[i].1.iter().map(|v| v.to_string()).collect())
            }
            (_, a) => panic!("unexpected read {a:?}"),
        };
        Ok(self.push(n))
    }

    fn item0(&mut self, _: Obj) -> Result<Obj> {
        Ok(self.push(Node::Series(0)))
    }

    fn iter(&mut self, obj: Obj) -> Result<Obj> {
        let items = match self.nodes[obj.0 as usize].clone() {
            Node::Root => (0..self.series.len()).map(Node::Series).collect(),
            Node::Cats => (0..self.categories.len()).map(Node::Category).collect(),
            Node::Values(v) => v.into_iter().map(Node::Value).collect(),
            _ => panic!("not iterable"),
        };
        Ok(self.push(Node::Iter(items, 0)))
    }

    fn next(&mut self, it: Obj) -> Result<Option<Obj>> {
        let item = match &mut self.nodes[it.0 as usize] {
            Node::Iter(items, pos) => {
                *pos += 1;
                items.get(*pos - 1).cloned()
            }
            _ => panic!("not an iterator"),
        };
        Ok(item.map(|n| self.push(n)))
    }

    fn len(&mut self, obj: Obj) -> Result<usize> {
        Ok(match &self.nodes[obj.0 as usize] {
            Node::Root => self.series.len(),
            Node::Series(i) => self.series[*i].1.len(),
            _ => panic!("no len"),
        })
    }

    fn truth(&mut self, obj: Obj) -> Result<bool> {
        match &self.nodes[obj.0 as usize] {
            Node::Bool(b) => Ok(*b),
            _ => panic!("no truth"),
        }
    }

    fn eq_int(&mut self, obj: Obj, n: i64) -> Result<bool> {
        match &self.nodes[obj.0 as usize] {
            Node::Int(i) => Ok(*i == n),
            _ => panic!("no int"),
        }
    }

    fn is_none(&mut self, _: Obj) -> Result<bool> {
        Ok(false)
    }

    fn format(&mut self, obj: Obj) -> Result<Text> {
        match &self.nodes[obj.0 as usize] {
            Node::Str(s) | Node::Value(s) => Ok(s.clone().into_bytes()),
            Node::Int(i) => Ok(i.to_string().into_bytes()),
            _ => panic!("no format"),
        }
    }

    fn escape(&mut self, obj: Obj, _: Escape) -> Result<Obj> {
        let escaped = match &self.nodes[obj.0 as usize] {
            Node::Str(s) => String::from_utf8(escape(s.as_bytes())).expect("text"),
            _ => panic!("no escape"),
        };
        Ok(self.push(Node::Str(escaped)))
    }

    fn numeric_str_val(&mut self, _: Obj, _: bool) -> Result<Obj> {
        Err(Error::NotImplemented(
            "a text table has no numeric categories".into(),
        ))
    }

    fn level_pt(&mut self, _: Obj) -> Result<(Text, Text)> {
        Err(Error::NotImplemented("a text table has one level".into()))
    }
}

fn slide(pkg: &mut Package) -> rusty_pptx_core::opc::PartId {
    let main = pkg.main_part().unwrap();
    let doc = Document::parse(
        b"<p:sld xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\"/>",
    )
    .unwrap();
    let slide = pkg.add_part(
        PackUri::new("/ppt/slides/slide1.xml").unwrap(),
        ct::PML_SLIDE,
        PartKind::Slide,
        PartBody::from_document(doc),
    );
    pkg.rels_mut(Owner::Part(main)).get_or_add(rt::SLIDE, slide);
    slide
}

#[test]
fn a_chart_written_attached_saved_reopened_and_rewritten() {
    let mut data = Table::new(
        vec!["a", "b"],
        vec![("S&1", vec!["1", "2.5"]), ("S2", vec!["3", "4"])],
    );
    let kind = writer_kind(COLUMN_CLUSTERED).unwrap();
    assert_eq!(kind, WriterKind::Bar);
    let xml = write(kind, COLUMN_CLUSTERED, &mut data).unwrap();
    assert!(String::from_utf8_lossy(&xml).contains("<c:v>S&amp;1</c:v>"));
    assert_eq!(data.series_xml_frames, [true, false]);

    let mut pkg = Package::default_template().unwrap();
    let slide_part = slide(&mut pkg);
    let r_id = add_chart_part(&mut pkg, slide_part, &xml, b"workbook".to_vec()).unwrap();
    assert_eq!(r_id, "rId1");
    let saved = pkg.save(Vec::new()).unwrap();

    let mut pkg = Package::open(&saved).unwrap();
    let main = pkg.main_part().unwrap();
    let slide_part = pkg.part_related_by(Owner::Part(main), rt::SLIDE).unwrap();
    let chart = pkg.related_part(Owner::Part(slide_part), "rId1").unwrap();
    assert_eq!(pkg.partname(chart).as_str(), "/ppt/charts/chart1.xml");
    let book = xlsx_part(&pkg, chart).unwrap().unwrap();
    assert_eq!(&*pkg.blob(book).unwrap(), b"workbook");

    let mut more = Table::new(
        vec!["x", "y", "z"],
        vec![
            ("One", vec!["1", "2", "3"]),
            ("Two", vec!["4", "5", "6"]),
            ("Three", vec!["7", "8", "9"]),
        ],
    );
    let doc = pkg.xml_mut(chart).unwrap();
    let space = doc.root();
    replace_series_data(doc, space, COLUMN_CLUSTERED, &mut more).unwrap();
    let text = String::from_utf8(pkg.blob(chart).unwrap().into_owned()).unwrap();
    assert_eq!(text.matches("<c:ser>").count(), 3);
    assert!(text.contains("<c:v>Three</c:v>") && !text.contains("S&amp;1"));
}

#[test]
fn a_corpus_chart_read_through_the_chart_model() {
    let deck = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../tests/corpus/upstream/cht-category-access.pptx");
    let mut pkg = Package::open_path(&deck).unwrap();
    let part = pkg
        .iter_parts()
        .into_iter()
        .find(|&p| pkg.partname(p).as_str() == "/ppt/charts/chart2.xml")
        .unwrap();
    let doc = pkg.xml_mut(part).unwrap();
    let chart = Chart(doc.root());
    assert_eq!(chart.chart_type(doc).unwrap(), XlChartType::ColumnClustered);
    let first = chart.x_charts(doc).unwrap()[0];
    let categories = Categories(first);
    let Flat::Levels {
        rows,
        levels_walked,
    } = categories.flattened_labels(doc, usize::MAX).unwrap()
    else {
        panic!("hierarchical categories");
    };
    assert_eq!(rows.len(), 8);
    assert_eq!(levels_walked, 2);
    assert!(rows.iter().all(|row| row.len() == 3));
}

/// Expected values are python-pptx 1.0.2's for the same deck (probe, CPython 3.13).
#[test]
fn a_corpus_chart_opened_through_chart_level_access() {
    let deck = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../tests/corpus/upstream/cht-chart-props.pptx");
    let mut pkg = Package::open_path(&deck).unwrap();
    for (name, titled) in [
        ("/ppt/charts/chart1.xml", false),
        ("/ppt/charts/chart2.xml", true),
    ] {
        let part = pkg
            .iter_parts()
            .into_iter()
            .find(|&p| pkg.partname(p).as_str() == name)
            .unwrap();
        let doc = pkg.xml_mut(part).unwrap();
        let chart = Chart(doc.root());
        assert_eq!(chart.has_title(doc).unwrap(), titled, "{name}");
        assert!(!chart.has_legend(doc).unwrap());
        assert_eq!(chart.category_axis(doc).unwrap().0, AxisKind::Category);
        chart.value_axis(doc).unwrap();
    }
}

fn part_named(pkg: &Package, name: &str) -> PartId {
    pkg.iter_parts()
        .into_iter()
        .find(|&p| pkg.partname(p).as_str() == name)
        .unwrap_or_else(|| panic!("no part {name}"))
}

fn placeholders(doc: &Document) -> Vec<NodeId> {
    let tree = slide::sp_tree(doc, doc.root()).unwrap();
    slide::ph_elms(doc, tree).unwrap()
}

fn add_movie_and_workbook(pkg: &mut Package, slide_part: PartId) {
    let doc = pkg.xml_mut(slide_part).unwrap();
    let tree = slide::sp_tree(doc, doc.root()).unwrap();
    let video = Video {
        blob: b"not a real movie".to_vec(),
        mime_type: Some("video/mp4".into()),
        filename: None,
    };
    let at = Geometry {
        x: 0,
        y: 0,
        cx: 914_400,
        cy: 914_400,
    };
    add_movie(pkg, slide_part, tree, &video, None, at).unwrap();
    let object = OleObject {
        blob: b"workbook".to_vec(),
        prog_id: Ok(ProgId::Xlsx),
        x: 1_828_800,
        y: 0,
        cx: None,
        cy: None,
        icon: None,
        icon_width: None,
        icon_height: None,
    };
    add_ole_object(pkg, slide_part, tree, object).unwrap();
}

fn frame_texts(pkg: &mut Package, part: PartId) -> Vec<String> {
    let doc = pkg.xml_mut(part).unwrap();
    placeholders(doc)
        .into_iter()
        .map(|sp| {
            let body = text::existing_tx_body(doc, sp).unwrap().unwrap();
            text::frame_text(doc, body).unwrap()
        })
        .collect()
}

/// A slide on the template's first layout, with the layout's title and subtitle filled in.
fn add_title_slide(pkg: &mut Package, texts: [&str; 2]) -> PartId {
    let main = pkg.main_part().unwrap();
    let layout = part_named(pkg, "/ppt/slideLayouts/slideLayout1.xml");
    let doc = pkg.xml_mut(layout).unwrap();
    let specs: Vec<_> = placeholders(doc)
        .into_iter()
        .take(texts.len())
        .map(|sp| slide::ph_spec(doc, sp).unwrap())
        .collect();

    let name = pkg.next_partname("/ppt/slides/slide%d.xml").unwrap();
    let body = Document::parse(slide::sld_xml().as_bytes()).unwrap();
    let new = pkg.add_part(
        name,
        ct::PML_SLIDE,
        PartKind::Slide,
        PartBody::from_document(body),
    );
    pkg.rels_mut(Owner::Part(new))
        .get_or_add(rt::SLIDE_LAYOUT, layout);
    let doc = pkg.xml_mut(new).unwrap();
    let tree = slide::sp_tree(doc, doc.root()).unwrap();
    for ((spec, text_value), number) in specs.iter().zip(texts).zip(1..) {
        let id = shapes::next_shape_id(doc, tree).unwrap();
        let sp = slide::add_placeholder(
            doc,
            tree,
            &id.to_string(),
            &format!("Placeholder {number}"),
            spec,
        )
        .unwrap();
        let body = text::existing_tx_body(doc, sp).unwrap().unwrap();
        text::set_frame_text(doc, body, text_value).unwrap();
    }

    let r_id = pkg.rels_mut(Owner::Part(main)).get_or_add(rt::SLIDE, new);
    let doc = pkg.xml_mut(main).unwrap();
    let root = doc.root();
    let list = ct_presentation::get_or_add_sldIdLst(doc, root).unwrap();
    let id = slide::next_slide_id(doc, list).unwrap().unwrap();
    slide::add_sld_id(doc, list, id, &r_id).unwrap();
    new
}

/// With `RUSTY_PPTX_ARTIFACT_MANIFEST` set (the task gate), the deck is written beside the
/// manifest and listed there for `scripts/validate_artifacts.py`.
fn list_artifact(name: &str, deck: &[u8]) {
    let Some(manifest) = std::env::var_os("RUSTY_PPTX_ARTIFACT_MANIFEST") else {
        return;
    };
    let manifest = Path::new(&manifest);
    let out = manifest.with_file_name(name);
    std::fs::write(&out, deck).unwrap();
    let mut file = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(manifest)
        .unwrap();
    writeln!(file, "{}", out.display()).unwrap();
}

#[test]
fn a_deck_built_from_rust_alone() {
    let mut pkg = Package::default_template().unwrap();
    add_title_slide(&mut pkg, ["Built from Rust", "no Python\nin the process"]);
    let second = add_title_slide(&mut pkg, ["Zażółć <&> \"quoted\"", ""]);
    add_movie_and_workbook(&mut pkg, second);
    let deck = pkg.save(Vec::new()).unwrap();
    list_artifact("rust_api_deck.pptx", &deck);

    let mut pkg = Package::open(&deck).unwrap();
    let main = pkg.main_part().unwrap();
    let doc = pkg.xml_mut(main).unwrap();
    let root = doc.root();
    let list = ct_presentation::get_or_add_sldIdLst(doc, root).unwrap();
    assert_eq!(doc.children(list).unwrap().count(), 2);
    let first = part_named(&pkg, "/ppt/slides/slide1.xml");
    let second = part_named(&pkg, "/ppt/slides/slide2.xml");
    assert_eq!(
        frame_texts(&mut pkg, first),
        ["Built from Rust", "no Python\nin the process"]
    );
    assert_eq!(frame_texts(&mut pkg, second), ["Zażółć <&> \"quoted\"", ""]);
    let layout = pkg
        .part_related_by(Owner::Part(second), rt::SLIDE_LAYOUT)
        .unwrap();
    assert_eq!(
        pkg.partname(layout).as_str(),
        "/ppt/slideLayouts/slideLayout1.xml"
    );
    let mut embedded: Vec<String> = pkg
        .iter_parts()
        .into_iter()
        .map(|p| pkg.partname(p).as_str().to_owned())
        .filter(|n| n.starts_with("/ppt/media/") || n.starts_with("/ppt/embeddings/"))
        .collect();
    embedded.sort();
    assert_eq!(
        embedded,
        [
            "/ppt/embeddings/Microsoft_Excel_Sheet1.xlsx",
            "/ppt/media/image1.png",
            // python-pptx names an EMF icon `.wmf`.
            "/ppt/media/image2.wmf",
            "/ppt/media/media1.mp4",
        ]
    );
}
