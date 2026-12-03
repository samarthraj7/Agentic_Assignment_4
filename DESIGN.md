# DESIGN.md: Aero Interactive inspired ExperimentMesh theme

## Source

- URL: https://www.aerointeractive.com/solutions/ui-ux-design
- Capture date: 2026-12-03
- Evidence: design-token extraction and a rendered page review performed locally

The source page is the visual reference for hierarchy, density and atmosphere. Reuse no Aero branding, logos, imagery or copy in ExperimentMesh.

## Design Summary

The reference uses a near-black canvas, restrained cyan accents and wide negative space. Thin gray borders define interface regions without drop shadows. Headings are large and light, while labels are small, uppercase and widely tracked. The interface should feel technical, calm and deliberate rather than like a colorful admin template.

## Design Tokens

### Colors

- Canvas: `#090909` (observed)
- Raised surface: `#111313` (inferred from screenshot)
- Sunken surface: `#141414` (observed input background)
- Border: `#2A2A2A` (observed)
- Primary text: `#EFEEEC` (observed)
- Secondary text: `#989C9B` (inferred from screenshot)
- Accent cyan: `#06AED4` (observed)
- Deep cyan: `#084B5A` (observed)
- Cyan glow: `rgba(6, 174, 212, 0.12)` (inferred)

Status colors retain distinct green, amber and red hues for accessibility. They should remain muted against the dark canvas.

### Typography

- Reference family: Satoshi for headings and body (observed)
- Application stack: `Satoshi, Avenir Next, Inter, system-ui, sans-serif`
- Page headings: 32–40 px, weight 400, tight line height
- Section headings: 15–17 px, weight 600
- Body: 14 px, line height 1.55
- Eyebrow and navigation labels: 11–12 px, uppercase, 0.08–0.12 em tracking

### Spacing and layout

- Base unit: 12 px (observed)
- Main content padding: 32–40 px on desktop, 16 px on mobile
- Card padding: 16–20 px
- Grid gap: 16 px
- Border radius: 4 px (observed)
- Shadows: none; use border and subtle cyan gradients instead
- Sidebar: narrow, dark and visually continuous with the canvas

## Components

- Header: translucent black surface with a hairline border and compact brand mark
- Sidebar navigation: uppercase section labels, quiet links and a cyan-accented active state
- Primary button: light fill with black text; cyan hover/focus treatment
- Secondary button: transparent fill, gray border and light text
- Inputs: `#141414` fill, `#2A2A2A` border and cyan focus ring
- Cards: near-black fill, 1 px gray border and 4 px radius
- Status badges: small, low-contrast tinted backgrounds with a leading dot
- Tables: dark header band, subtle row separators and cyan hover feedback
- Charts: cyan as the primary series, restrained supporting colors and faint grid lines

## Page Patterns

- Keep the persistent header and left navigation because they support the product workflow.
- Give each view a spacious editorial heading before operational cards.
- Use a faint cyan radial glow behind the main experiment launcher and nowhere else.
- Prefer bordered sections and whitespace over stacked shadows or decorative gradients.
- On screens below 900 px, move navigation above the content and collapse multi-column grids.

## Content Style

- Use direct task language: “Create experiment plan,” “Approve and run,” and “Connect computers.”
- Keep support copy short and practical.
- Use uppercase labels only for navigation groups and small system annotations.
- Preserve user-friendly workload names and explanations already present in ExperimentMesh.

## Agent Build Instructions

1. Keep all existing IDs, data attributes and controls so the dashboard behavior remains unchanged.
2. Apply the token set through CSS custom properties in `hub/web.py`.
3. Use a permanent dark theme rather than switching with the operating-system preference.
4. Do not import Aero assets, fonts, logos or copy.
5. Retain visible focus states and sufficient contrast for status text.
6. Verify desktop, 900 px and 560 px layouts after the change.

## Rerun Inputs

```text
workflow: firecrawl-website-design-clone
source_url: https://www.aerointeractive.com/solutions/ui-ux-design
target_stack: dependency-free HTML/CSS/JavaScript embedded in Python
output: DESIGN.md and implemented dashboard theme
```
