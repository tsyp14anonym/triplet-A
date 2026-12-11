# What every incident is supposed to do

This is the reference the traces are judged against. A trace is a text file per incident type, written by
`src/scripts/trace_incidents.py`. Its rows are seconds since the incident was triggered; the vehicle columns are exactly what
the bridge publishes to the 3D renderer (position of the body centre plus the incident slide offset, speed, road).

## Rules for ALL incidents (physical and visual)

1. **No teleports.** A published body never moves farther in one step (1/15 s) than its speed allows (plus a few cm). No
   sideways jumps, no jumps into or out of another lane, no jumps at the end of a scene.
2. **No spins.** Heading never changes by more than ~25 deg in one step at normal speeds.
3. **No impossible speeds.** No vehicle goes from 7 m/s to 0 in one step except at the scripted impact of a crash.
4. **No two bodies overlap** (drawn through each other), at any time, ever. Cars in a queue keep a gap; a parked police car and
   a passing tow never share space; wrecks are separated along the contact normal.
5. **No collisions except the scripted one.** SUMO's collision list should contain only the crash an incident choreographs.
   Any other collision means units or traffic drove into each other, which is a failure.
6. **Responders obey roads.** Units drive in their lane, stop where their stop line is, stack behind each other in the lane
   (never on the pavement or in the opposite lane unless a flagger waves them through an empty oncoming lane).
7. **Traffic is managed, not frozen.** Cars behind a closure queue in lane and are waved through one by one by the flagger
   into the empty oncoming lane, or are rerouted; a long standing jam of civilians is a failure. After the scene clears,
   the queue discharges.
8. **Everything ends.** The incident reaches `resolved` by itself in reasonable time (a crash scene ~5-8 min, a fire ~5 min,
   service rounds ~5-10 min). All wrecks are towed, all units leave and return to their depot or resume patrol, all lane
   closures and junction controls are released, no follow-on (secondary) incident is left open.
9. **No unit appears from nowhere or vanishes.** A vehicle leaves the published set only when it is towed away/garaged;
   it never blinks out while still on the road.
10. **Workflow order is respected** (see per type). Calls come first (callers phone the facility, the facility hangs up, then the
    unit is dispatched), then the unit drives, arrives, works, leaves.
11. **Logical engine state.** The `PHASE`, `NOTE` and `REQUEST` lines must agree with what the vehicles do in the 1 Hz table
    (a unit reported `on_scene` must be standing at its stop; a unit `returning` must be driving away; no request flapping
    between assigned and unassigned each step).

## Per type

**rear_end** (collision): a following car hits a braking car on a midblock street. Phases: approach -> sliding (impact,
bodies separate and slide/rest) -> responding (police traffic control + ambulance + two tows requested; callers phone first)
-> working (flagger holds traffic, police report, medical care) -> recovery (tows load the wrecks only after report and care are
done) -> cleanup -> resolved. Police and ambulance stop in lane behind the wrecks (anchor), tows use the slot ahead of the
wrecks. The oncoming lane is used by the flagger to pass queued cars one at a time.

**red_light_tbone** (collision at a signalised junction): a car runs a red light into crossing traffic. Phases as above plus
junction control: police take the signal, traffic alternates; responders hold on the approaches in lane (no roadside
parking offset); two wrecks are recovered by two tows staged behind each wreck; the junction is released only after cleanup.

**unsafe_overtake** (collision): a car passes in the oncoming lane and meets an oncoming car head-on; both brake late. Severe:
ambulance, fire, police x2, tows. Same scene/recovery rules.

**secondary_collision** (an unscripted contact becomes an incident): wrecks separated, normal response. Should be rare.

**breakdown**: a car coasts to a stop in lane/kerb, hazards on; police and an aid tow come; the car is towed; reopen.

**vehicle_fire**: a car catches fire while driving, coasts, stops; fire engine extinguishes it (water only when an engine is
physically on scene and ordered to attack), police control traffic, tow recovers the burnt wreck AFTER extinguishing.

**lost_load**: a truck sheds cargo onto the road; police and aid/tow clear it; no collision should occur.

**building_fire**: a building burns; fire engines, ambulance, police respond; engines park abreast of the building, crews work,
fire is extinguished, units leave; traffic is kept off the scene but flows elsewhere.

**water_main_break**: a pipe bursts; a utility crew (UTL) and police arrive, water flows, the crew repairs, traffic is slowed or
rerouted around the flooded stretch, then everything reopens.

**signal_failure**: a junction's signals go dark -> all-way stop behaviour; police take over manual control when they arrive;
a utility crew repairs the signal; control returns to normal. No cars should collide in the junction while it is dark.

**garbage_collection**: a refuse truck leaves the sanitation depot, stops by each container on its round, the crew empties it,
the truck moves on and finally returns to the depot. Calm, no traffic disruption beyond the truck itself.
