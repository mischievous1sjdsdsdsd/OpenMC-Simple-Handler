// OpenMC Smart Simulator -- parametric CAD model (OpenSCAD)
// All dimensions in centimetres. Generated from parsed params.
// This is the SAME geometry the OpenMC script builds.
$fn = 48;
r_fuel = 0.4096;       // fuel pellet/fill radius
r_clad_in = 0.4180;    // clad inner radius
r_clad_out = 0.4750;   // clad outer radius
pitch = 1.8000;        // lattice pitch
H = 100.0000;         // active height

module pin() {
  translate([0,0,-H/2]) {
    cylinder(h=H, r=r_fuel);
    difference() {
      cylinder(h=H, r=r_clad_out);
      cylinder(h=H, r=r_clad_in);
    }
  }
}
n_rings = 2; n_pins = 19;
tank_edge = 4.9750;
module hex_tank(edge, h, wall) {
  translate([0,0,-h/2])
    difference() {
      cylinder(h=h, r=edge, $fn=6);
      cylinder(h=h+2*wall, r=edge-wall, $fn=6);
    }
}
translate([0.0000, 0.0000, 0]) pin();
translate([0.9000, -1.5588, 0]) pin();
translate([1.8000, 0.0000, 0]) pin();
translate([0.9000, 1.5588, 0]) pin();
translate([-0.9000, 1.5588, 0]) pin();
translate([-1.8000, 0.0000, 0]) pin();
translate([-0.9000, -1.5588, 0]) pin();
translate([1.8000, -3.1177, 0]) pin();
translate([2.7000, -1.5588, 0]) pin();
translate([3.6000, 0.0000, 0]) pin();
translate([2.7000, 1.5588, 0]) pin();
translate([1.8000, 3.1177, 0]) pin();
translate([0.0000, 3.1177, 0]) pin();
translate([-1.8000, 3.1177, 0]) pin();
translate([-2.7000, 1.5588, 0]) pin();
translate([-3.6000, 0.0000, 0]) pin();
translate([-2.7000, -1.5588, 0]) pin();
translate([-1.8000, -3.1177, 0]) pin();
translate([0.0000, -3.1177, 0]) pin();
hex_tank(tank_edge, H, 0.2);
