# Multimodal Requirements

## Evidence Ledger

Create an evidence ledger before modeling. Every dimensional or functional claim
must have one of these labels:

| Label | Meaning | May drive final geometry? |
|---|---|---|
| `measured` | Caliper, gauge, or verified physical measurement | Yes |
| `manufacturer` | Official drawing or datasheet | Yes, after revision check |
| `derived` | Computed from measured/manufacturer values | Yes, document formula |
| `estimated` | Inferred from image, listing, or rough comparison | Prototype only |
| `preference` | User-selected appearance or behavior | Yes |
| `unknown` | Not yet known | No final physical-fit claim |

For each image, record view direction, scale reference, hidden areas, perspective,
and what cannot be established. Ask for front, side, top, rear, interior, and a
caliper photo when the missing evidence changes fit or fabrication.

## Multimodal Agent Roles

For substantial work, use independent agents when available:

1. **Vision/requirements agent**: extracts visible form, dimensions, controls,
   uncertainties, and contradictions. It does not model.
2. **Product architect**: selects part split, materials, process, interfaces,
   access, fasteners, and modeling route.
3. **Modeling agent**: builds the source model and exports candidate parts.
4. **Manufacturing reviewer**: checks process constraints, orientation,
   supports, strength, tolerance, and serviceability.
5. **QA/release agent**: receives raw files and requirements, not the expected
   verdict; runs independent verification and packaging.

Run vision extraction and datasheet/measurement review in parallel. Resolve
conflicts before freezing the dimensional baseline.

## Requirement Freeze

Before final modeling, freeze:

- Overall envelope and intended orientation.
- All purchased or mating component dimensions.
- Functional openings and keepout volumes.
- Assembly and removal direction.
- Fasteners, inserts, adhesives, and tools.
- Material, process, printer class, and likely tolerance.
- Appearance, color boundaries, texture, and visible seams.
- Service access, cable routing, connector strain relief, and heat.
- Deliverables and print-shop expectations.

If dimensions remain estimated, design a fit coupon or adjustable interface and
label the release as prototype. Do not claim guaranteed fit.

## Image-to-Geometry Rules

- Correct perspective before tracing a silhouette.
- Use several views or a known planar reference.
- Preserve design intent, not camera distortion.
- Avoid interpreting shadows, highlights, screen content, or detached preview
  blocks as physical geometry.
- Compare final front/side/top/isometric renders against references at matched
  viewpoints.
- Use image overlays for silhouette checks, but use dimensions for fit checks.
