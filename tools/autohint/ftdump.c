/* One line per glyph of a face loaded by FreeType with FT_LOAD_DEFAULT:
 *   ftdump <font> <ppem> [face-index [gid]]  ->  "gid advance x0 y0 x1 y1" (26.6); with a
 *   gid, the glyph's points "x y on-curve"
 * Build against a FreeType 2.14.3 made with HarfBuzz (`--with-harfbuzz=yes`): Pillow 13.0.0's
 * libfreetype links libharfbuzz (`otool -L`), which gives glyphs their styles from GSUB. */
#include <stdio.h>
#include <stdlib.h>
#include <ft2build.h>
#include FT_FREETYPE_H
#include FT_OUTLINE_H

int main(int argc, char **argv) {
  if (argc < 3) return 2;
  long only = argc > 4 ? atol(argv[4]) : -1;
  FT_Library lib;
  FT_Face face;
  if (FT_Init_FreeType(&lib)) return 1;
  if (FT_New_Face(lib, argv[1], argc > 3 ? atoi(argv[3]) : 0, &face)) {
    puts("open-error");
    return 0;
  }
  if (FT_Set_Pixel_Sizes(face, 0, (FT_UInt)atoi(argv[2]))) {
    puts("size-error");
    return 0;
  }
  for (FT_Long gid = 0; gid < face->num_glyphs; gid++) {
    if (only >= 0 && gid != only) continue;
    if (FT_Load_Glyph(face, (FT_UInt)gid, FT_LOAD_DEFAULT)) {
      printf("%ld err\n", gid);
      continue;
    }
    if (only >= 0) {
      FT_Outline *o = &face->glyph->outline;
      for (int i = 0; i < o->n_points; i++)
        printf("%ld %ld %d\n", (long)o->points[i].x, (long)o->points[i].y, o->tags[i] & 1);
      continue;
    }
    FT_BBox box = {0, 0, 0, 0};
    if (face->glyph->format == FT_GLYPH_FORMAT_OUTLINE)
      FT_Outline_Get_CBox(&face->glyph->outline, &box);
    printf("%ld %ld %ld %ld %ld %ld\n", gid, (long)face->glyph->metrics.horiAdvance,
           (long)box.xMin, (long)box.yMin, (long)box.xMax, (long)box.yMax);
  }
  return 0;
}
