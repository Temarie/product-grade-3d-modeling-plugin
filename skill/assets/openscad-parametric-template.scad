/*
  Generic parametric enclosure template.
  Units: millimeters.
  Export only one printable part at a time.
*/

$fn = 64;
part = "assembly"; // "body", "lid", "fit_coupon", "assembly"

outer = [80, 55, 32];
wall = 2.4;
floor_t = 2.4;
lid_t = 2.4;
fit_clearance = 0.30;
corner_r = 4;

assert(min(outer) > wall * 4, "Outer dimensions are too small for wall thickness.");
assert(wall >= 1.2, "Wall thickness is below the template minimum.");
assert(fit_clearance >= 0, "Fit clearance cannot be negative.");

module rounded_box(size, radius) {
  hull() {
    for (x = [radius, size[0] - radius])
      for (y = [radius, size[1] - radius])
        translate([x, y, 0])
          cylinder(h = size[2], r = radius);
  }
}

module body() {
  difference() {
    rounded_box(outer, corner_r);
    translate([wall, wall, floor_t])
      rounded_box(
        [outer[0] - 2 * wall, outer[1] - 2 * wall, outer[2]],
        max(corner_r - wall, 0.5)
      );
  }
}

module lid() {
  lip_h = 3;
  difference() {
    union() {
      rounded_box([outer[0], outer[1], lid_t], corner_r);
      translate([wall + fit_clearance, wall + fit_clearance, lid_t])
        rounded_box(
          [
            outer[0] - 2 * (wall + fit_clearance),
            outer[1] - 2 * (wall + fit_clearance),
            lip_h
          ],
          max(corner_r - wall, 0.5)
        );
    }
    translate([2 * wall, 2 * wall, lid_t])
      cube(
        [
          outer[0] - 4 * wall,
          outer[1] - 4 * wall,
          lip_h + 1
        ]
      );
  }
}

module fit_coupon() {
  difference() {
    cube([30, 16, 8]);
    translate([5, 4, 2])
      cube([20 + fit_clearance, 8 + fit_clearance, 8]);
  }
}

if (part == "body") {
  body();
} else if (part == "lid") {
  lid();
} else if (part == "fit_coupon") {
  fit_coupon();
} else {
  body();
  translate([0, outer[1] + 10, 0]) lid();
}
