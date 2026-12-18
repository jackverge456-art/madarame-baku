# Design: Ledger

Replaces the lavender palette. The previous direction failed WCAG contrast (35 of 49 measured text elements below 4.5:1).

## Direction
A dark ink ledger. The page is near-black slate, with panels one step lighter. Gold is the single accent, used for the currency symbol, primary buttons, the active command, and section labels. Red is no longer used for decoration.

## Tokens
- `--bg` #15171d (ink), `--card` #1e222b, `--side` #101217, `--code` #262b36, `--line` #353c4a, `--hover` #2a303c
- `--text` #f4f1ea, `--muted` #c3cad6
- `--accent` #e0b04f (gold), `--accent-ink` #15171d
- Type: system UI stack for chrome; monospace for command names and code only.

## Rules
- Text needs 4.5:1 contrast; large text 3:1. Both default and light user backgrounds were measured.
- Focus: 3px gold outline on `:focus-visible`.
- Under 760px the sidebar stacks above the content and the grids go to one column.
- Users who saved a background keep it. "Reset to default" returns to ink.

## Anti-references
- Lavender-on-lavender panels with red section labels.
