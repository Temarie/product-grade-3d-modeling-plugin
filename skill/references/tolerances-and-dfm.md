# Tolerances and Design for Manufacture

These are starting points, not universal guarantees. Calibrate the actual
machine, material, orientation, and supplier with coupons.

## Fit Strategy

- Record nominal size and bilateral/unilateral tolerance separately.
- Distinguish clearance, transition, press, snap, sliding, rotating, and cosmetic
  fits.
- Add clearance to the correct mating surface; do not uniformly scale the model.
- Include coating, paint, sanding, inserts, adhesive, and thermal effects.
- Test the most sensitive interface before committing to the full product.

## FDM Starting Ranges

- General sliding clearance per side: about 0.20-0.35 mm.
- Loose removable panels: about 0.30-0.50 mm per side.
- Printed-in-place moving gaps: often 0.40-0.60 mm or more.
- Minimum robust wall with a 0.4 mm nozzle: typically 1.2 mm; product housings
  often use 1.8-2.4 mm plus ribs.
- Small holes commonly print undersize; model and coupon them explicitly.

Do not copy these ranges blindly. Resin, SLS, MJF, CNC, casting, and molding have
different behavior.

## Other Process Checks

### SLA, MSLA, and DLP

- Validate resin-specific minimum walls, unsupported islands, drain/vent holes,
  trapped resin, suction cups, support contact access, and cure distortion.
- Hollow parts require at least two properly placed openings and a cleaning plan.
- Separate appearance surfaces from support-contact surfaces.

### SLS and MJF

- Validate minimum wall, escape holes, powder removal, nesting clearance, heat
  accumulation, and thin-feature warpage.
- Do not treat unsintered powder as removable unless tools can reach the cavity.

### CNC Machining

- Define stock, setups, datums, tool access, minimum internal radius, hole depth,
  thread standard, workholding surfaces, and inspection access.
- Internal corners cannot be sharper than the selected cutter. Deep narrow
  pockets and high aspect-ratio tools require explicit machinist approval.
- Specify tolerances by function and process capability, not by applying one
  tight tolerance to the entire drawing.

### Injection Molding and Casting

- Define parting line, pull direction, draft, shutoffs, slides/lifters, ejector
  access, gates, vents, uniform wall strategy, ribs, bosses, sink risk, weld
  lines, and process/material shrink.
- Identify every undercut. A visually plausible solid is not moldable merely
  because it is watertight.

### Sheet Metal and Laser/Waterjet

- Define material/thickness, inside bend radius, bend allowance or K-factor,
  reliefs, grain direction, minimum flange, hole-to-bend distance, flat-pattern
  scale, kerf compensation, and forming sequence.
- Check that the folded assembly and flat pattern describe the same revision.

### Tolerance Stack and GD&T

- Build a stack for every critical closing, fit, alignment, and motion loop.
- Select datum references that match manufacturing and inspection setup.
- Use standards such as ISO 286 and ISO 1101/ASME Y14.5 only when the project
  requires them and the drawing correctly defines the datum reference frame.
- Record supplier capability and inspection method before assigning tight
  tolerances.

## Enclosures

Check:

- Component body, pins, solder joints, connectors, plugs, and removal envelope.
- Cable connector length, strain relief, and bend radius.
- Button/switch travel and keycap envelope.
- Display active area, bezel, ribbon cable, and viewing angle.
- Battery swelling allowance and electrical isolation.
- Heat sources, airflow, vents, and material temperature limits.
- Boss wall thickness, screw engagement, insert installation, and driver access.
- Rear cover removal without disconnecting fragile wires.
- Feet, center of gravity, anti-slip pads, and desk cable exit.

## Strength and Printability

- Orient layer lines for load paths.
- Avoid unsupported ceilings or provide chamfers/bridges/support access.
- Add fillets at load-bearing roots and ribs at broad thin walls.
- Avoid sharp internal corners that concentrate stress.
- Prevent trapped support and uncleanable cavities.
- Ensure text, grooves, snap hooks, and decorative borders exceed process minimums.
- Inspect first layer contact and avoid isolated tiny islands.

## Fasteners

Specify screw standard, diameter, length, head, insert/nut, pilot hole, clearance
hole, counterbore/countersink, boss outside diameter, engagement, and quantity.
Do not mix M2, M2.5, and M3 hardware in a design without an explicit BOM.

## Physical Validation Ladder

1. Printer/material calibration coupon.
2. Critical interface coupon.
3. Functional subassembly.
4. Full first article.
5. Corrective revision.
6. Production release.

Digital checks cannot certify actual fit, surface finish, stiffness, tactile
behavior, color, or supplier process capability.
