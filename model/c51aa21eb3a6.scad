// OpenMC Smart Simulator -- parametric CAD model (OpenSCAD)
// All dimensions in centimetres. Generated from parsed params.
// This is the SAME geometry the OpenMC script builds.
$fn = 48;
r_fuel = 0.4096;       // fuel pellet/fill radius
r_clad_in = 0.4180;    // clad inner radius
r_clad_out = 0.4750;   // clad outer radius
pitch = 1.2600;        // lattice pitch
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
n_plates = 1;
plate_width = 10.0000;
for (k = [0:n_plates-1])
  translate([-(n_plates-1)*pitch/2 + k*pitch, 0, 0])
    cube([2*r_fuel, plate_width, H], center=true);
