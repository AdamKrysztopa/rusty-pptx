//! Tables: grid, rows and cells.

use std::rc::Rc;

use super::bullet::Inherits;
use super::ctx::{Ctx, Res};
use super::model::{CellModel, RowModel, TableModel};
use super::source::Source;
use crate::xml::{Document, NodeId};

impl<S: Source> Ctx<'_, S> {
    /// The `a:tbl` of a graphic frame. `path` is the shape's; each cell steps it by row and column.
    pub(super) fn table(&mut self, doc: &Document, tbl: NodeId, owner: S::Part) -> Res<TableModel> {
        let q = Rc::clone(&self.q);
        let mut table = TableModel::default();
        if let Some(grid) = doc.first_child_named(tbl, &q.tbl_grid)? {
            for col in doc.children(grid)? {
                if self.is(doc, col, &q.grid_col)? {
                    table
                        .column_widths
                        .push(self.int_attr(doc, col, &q.w)?.unwrap_or(0));
                }
            }
        }
        for tr in doc.children(tbl)? {
            if !self.is(doc, tr, &q.tr)? {
                continue;
            }
            let row_index = table.rows.len() as u32;
            let mut row = RowModel {
                height: self.int_attr(doc, tr, &q.h)?.unwrap_or(0),
                cells: Vec::new(),
            };
            for tc in doc.children(tr)? {
                if !self.is(doc, tc, &q.tc)? {
                    continue;
                }
                self.path.push(row_index);
                self.path.push(row.cells.len() as u32);
                let cell = self.cell(doc, tc, owner);
                self.path.truncate(self.path.len() - 2);
                row.cells.push(cell?);
            }
            table.rows.push(row);
        }
        Ok(table)
    }

    fn cell(&mut self, doc: &Document, tc: NodeId, owner: S::Part) -> Res<CellModel> {
        let q = Rc::clone(&self.q);
        let text_frame = match doc.first_child_named(tc, &q.a_tx_body)? {
            Some(body) => Some(self.text_frame(doc, body, owner, Inherits::Nothing)?),
            None => None,
        };
        let grid_span = self.int_attr(doc, tc, &q.grid_span)?.unwrap_or(1);
        let row_span = self.int_attr(doc, tc, &q.row_span)?.unwrap_or(1);
        let h_merge = self.bool_attr(doc, tc, &q.h_merge)?.unwrap_or(false);
        let v_merge = self.bool_attr(doc, tc, &q.v_merge)?.unwrap_or(false);
        Ok(CellModel {
            text_frame,
            is_merge_origin: (grid_span > 1 && !v_merge) || (row_span > 1 && !h_merge),
            is_spanned: h_merge || v_merge,
            span_height: row_span,
            span_width: grid_span,
        })
    }
}
