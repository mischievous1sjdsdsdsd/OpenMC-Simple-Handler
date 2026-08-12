// OpenMC Smart Simulator -- parametric CAD model (OpenSCAD)
// All dimensions in centimetres. Generated from parsed params.
// This is the SAME geometry the OpenMC script builds.
$fn = 48;
r_fuel = 3.8500;       // fuel pellet/fill radius
r_clad_in = 3.8500;    // clad inner radius
r_clad_out = 4.1500;   // clad outer radius
pitch = 8.3200;        // lattice pitch
H = 37.0000;         // active height

module pin() {
  translate([0,0,-H/2]) {
    cylinder(h=H, r=r_fuel);
    difference() {
      cylinder(h=H, r=r_clad_out);
      cylinder(h=H, r=r_clad_in);
    }
  }
}
// reflector: H2O 30.0cm sides=bottom,side
n_rings = 2; n_pins = 19;
tank_edge = 24.9500;
module hex_tank(edge, h, wall) {
  translate([0,0,-h/2])
    difference() {
      cylinder(h=h, r=edge, $fn=6);
      cylinder(h=h+2*wall, r=edge-wall, $fn=6);
    }
}
translate([0.0000, 0.0000, 0]) pin();
translate([4.1600, -7.2053, 0]) pin();
translate([8.3200, 0.0000, 0]) pin();
translate([4.1600, 7.2053, 0]) pin();
translate([-4.1600, 7.2053, 0]) pin();
translate([-8.3200, 0.0000, 0]) pin();
translate([-4.1600, -7.2053, 0]) pin();
translate([8.3200, -14.4107, 0]) pin();
translate([12.4800, -7.2053, 0]) pin();
translate([16.6400, 0.0000, 0]) pin();
translate([12.4800, 7.2053, 0]) pin();
translate([8.3200, 14.4107, 0]) pin();
translate([0.0000, 14.4107, 0]) pin();
translate([-8.3200, 14.4107, 0]) pin();
translate([-12.4800, 7.2053, 0]) pin();
translate([-16.6400, 0.0000, 0]) pin();
translate([-12.4800, -7.2053, 0]) pin();
translate([-8.3200, -14.4107, 0]) pin();
translate([0.0000, -14.4107, 0]) pin();
hex_tank(tank_edge, H, 0.2);
module refl_side() { translate([0,0,-H/2])
  difference() {
    cylinder(h=H, r=tank_edge+30.0000, $fn=6);
    cylinder(h=H, r=tank_edge, $fn=6);
  } }
refl_side();
module refl_bottom() { translate([0,0,-H/2-30.0000])
  cylinder(h=30.0000, r=tank_edge+30.0000, $fn=6); }
refl_bottom();
