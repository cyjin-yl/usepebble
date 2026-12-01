// Pebble A0 open service tray. Datums use the PCB top view; +Y points to USB.
include <dimensions.scad>
$fn = 72;
show_board = false; // use -D 'show_board=true' for an assembly preview
assert(wall >= 1.2 && floor >= 1.2);
assert(clearance_xy >= pcb_outline_tolerance + print_xy_tolerance);
assert(post_diameter + 2*(print_xy_tolerance+pcb_hole_position_tolerance)
       < pcb_hole_diameter-pcb_hole_diameter_tolerance);

module rounded_box(w, h, r, z) {
    linear_extrude(height=z)
        translate([r,r]) offset(r=r) square([w-2*r,h-2*r]);
}

module fit_tray() {
    offset_xy = wall + clearance_xy;
    difference() {
        translate([-offset_xy,-offset_xy,0])
            rounded_box(outer_width,outer_height,pcb_radius+offset_xy,tray_height);
        translate([-clearance_xy,-clearance_xy,floor])
            rounded_box(pcb_width+2*clearance_xy,pcb_height+2*clearance_xy,
                        pcb_radius+clearance_xy,tray_height);
        // Open-ended USB notch permits plug overmolds and service access.
        translate([usb_cutout_center_x-usb_cutout_width/2,pcb_height-clearance_xy,
                   board_z-1.5]) cube([usb_cutout_width,2*offset_xy,tray_height]);
        // Contacts remain reachable; this is not a mating pogo-pin dock.
        translate([dock_center[0]-(dock_contacts-1)*dock_pitch/2-1.2,
                   dock_center[1]-dock_slot_height/2,-0.1])
            cube([(dock_contacts-1)*dock_pitch+2.4,dock_slot_height,floor+0.2]);
        translate([switch_center[0],switch_center[1],-0.1])
            cylinder(h=floor+0.2,d=switch_access_diameter);
        // No tray floor in the module antenna region: reserve air and avoid
        // turning the mechanical template into an unverified RF enclosure.
        translate([antenna_keepout_xy[0],antenna_keepout_xy[1]-wall-clearance_xy,-0.1])
            cube([antenna_keepout_xy[2]-antenna_keepout_xy[0],
                  antenna_keepout_xy[3]+wall+clearance_xy,floor+0.2]);
    }
    for (at = locating_holes) translate([at[0],at[1],floor-0.1]) {
        cylinder(h=board_z-floor+0.1,d=boss_diameter);
        cylinder(h=board_z-floor+pcb_thickness+pcb_thickness_tolerance,d=post_diameter);
    }
}

fit_tray();
if (show_board) color([0.1,0.45,0.2,0.5])
    translate([0,0,board_z]) rounded_box(pcb_width,pcb_height,pcb_radius,pcb_thickness);
