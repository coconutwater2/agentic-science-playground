# Page-plan and local-edit interface

All JSON is UTF-8. Coordinates are inches from the slide's top-left corner: `[x, y, width, height]`. Use `deck_tool.py inspect` to obtain actual slide dimensions, layout names/indexes, placeholder indexes, and shape IDs. The tool rejects element bounds outside the slide rather than silently clipping them.

## Generation plan

Top-level fields:

| Field | Type | Meaning |
|---|---|---|
| `case_id` | string | Copied from actual case input. |
| `deck_title` | string | Editable document title metadata. |
| `keep_template_slides` | boolean | Default `false`: remove example slides but retain masters/layouts/theme. |
| `style` | object | Optional `font_family`, `title_font_size`, `title_color`, and `body_style`. Omit font family to inherit template behavior where possible. |
| `slides` | array | Exactly the required number of slide specifications. |

Slide fields:

| Field | Type | Meaning |
|---|---|---|
| `id` | string | Stable page identifier such as `S03`. |
| `role` | string | Narrative function, not a generic label alone. |
| `title` | string | Specific page title. |
| `claim` | string | One supported takeaway used for planning/evidence review. |
| `layout` | integer or string | Actual layout index, exact name, or unique substring. |
| `title_bbox` | `[x,y,w,h]` | Only for layouts without a title placeholder. |
| `title_font_size` | number | Optional point size; follow template hierarchy. |
| `bullets` | array | Convenience body content; strings or paragraph objects. |
| `body_placeholder` | integer | Actual body placeholder index. |
| `body_bbox` | `[x,y,w,h]` | Used when no body placeholder is specified. |
| `elements` | array | Ordered text, bullet, image, and table objects. |
| `notes` | string | Actual speaker narrative and transition. |
| `evidence` | array | Source locators supporting this page. |
| `uncertainty` | array | Specific unresolved limits, not generic disclaimers. |

Paragraph objects support `text`, `level` (zero-based), `bullet`, `bullet_char`, `font_size`, `font_family`, `bold`, `color`, and `space_after`. Prefer only `text` and `level` unless the task requires additional styling.

Evidence entries should contain:

```json
{
  "source_id": "paper",
  "locator": "p. 7, Table 2, row labeled method A",
  "quote": "A short exact source excerpt",
  "supports": ["page claim", "reported value"]
}
```

The builder appends evidence and uncertainties to speaker notes and writes a separate evidence map. The `quote` is for verification, not necessarily visible slide text.

## Elements

### Text or bullets

```json
{
  "kind": "text",
  "placeholder": 1,
  "paragraphs": [{"text": "Short editable line", "level": 0}],
  "style": {"font_size": 18, "space_after": 6},
  "source": "paper p. 5, Results"
}
```

Use `placeholder` **or** `bbox`; an explicit `bbox` creates a new text box. `kind: "bullets"` uses editable bullet paragraphs. `items` is an alias for `paragraphs`; `text` accepts a plain string.

### Source image

```json
{
  "kind": "image",
  "path": "/app/work/assets/figure-2a.png",
  "bbox": [0.8, 1.3, 7.6, 4.5],
  "fit": "contain",
  "source": "paper p. 6, Fig. 2a; crop sidecar figure-2a.png.json",
  "caption": "Fig. 2a. Caption consistent with the source.",
  "caption_height": 0.3,
  "caption_font_size": 10
}
```

`contain` preserves the full image and aspect ratio; `cover` fills the box with centered cropping; `stretch` is available but normally inappropriate for scientific figures. Reserve space for the caption below the image box. Source metadata is also stored as picture alternative text.

### Native editable table

```json
{
  "kind": "table",
  "bbox": [0.8, 1.5, 11.5, 3.5],
  "columns": ["Method", "Metric", "Conditions"],
  "rows": [["A", "exact source value", "exact source condition"]],
  "style": {"font_size": 13},
  "source": "paper p. 7, Table 2"
}
```

Do not transpose columns, drop units, or round values to make a table fit. Reduce rows or split content within the authorized page count instead.

## Local-edit operations

Top level:

```json
{
  "case_id": "actual-case-id",
  "reason": "Requested change and evidence reason",
  "operations": []
}
```

All slide numbers are one-based. Identify existing shapes by `shape_id`, `shape_name`, `placeholder`, or `target: "title"`; use inspection output rather than guesses.

| Action | Required fields | Behavior |
|---|---|---|
| `update_text` | `slide`, target, `text` or `paragraphs` | Replaces only the target shape's text. Optional `style`, `bullet`. |
| `update_title` | `slide`, `text` | Targets the existing title placeholder. |
| `set_notes` | `slide`, `text` | Replaces speaker notes on one slide. |
| `add_text` | `slide`, `bbox`, `text`/`paragraphs` | Adds one editable text box. |
| `add_image` | `slide`, `path`, `bbox` | Adds a source-faithful image; optional `fit`, `source`, `caption`. |
| `replace_image` | `slide`, target, `path` | Uses the old image bounds; optional `fit`, `source`. |
| `move_shape` | `slide`, target, `bbox` | Changes only that shape's geometry. |
| `delete_shape` | `slide`, target | Deletes the identified shape only. |
| `move_slide` | `slide`, `to` | Moves one slide to a new one-based position. |
| `delete_slide` | `slide` | Removes one slide; must be explicitly authorized. |

The edit command writes a change record containing base/final hashes, operations, shape-level diff, and rollback source. Review it for unintended changes. Source evidence is not automatically recomputed after arbitrary text edits; the Agent must update `evidence_map.json` and reverify the changed claims against the material.
