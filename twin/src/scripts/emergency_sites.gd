class_name EmergencySites
extends RefCounted

## The emergency stations and depots of the city: who is stationed where. The CityLayout finds each station a straight
## street, an apron for its parked units beside it and (for stations with a building) a lot behind the apron, before any
## other building is placed; tools/compute_emergency_depots.gd then writes sumo/emergency_depots.json from that.
##
## ``landmark`` names a place in sumo/city_geo.json; ``near`` is a place given as fractions of the city's width and depth
## (0, 0 = north-west corner).

const STATIONS := [
	{"id": "POLICE-HQ", "label": "Police Headquarters", "landmark": "police_hq", "facility": "police_hq", "model": "large_a",
		"units": [["POL-1", "police", "patrol"], ["POL-2", "police", "patrol"], ["POL-3", "police", "garaged"], ["POL-4", "police", "garaged"]]},
	{"id": "HOSPITAL-A", "label": "Hospital A EMS", "landmark": "hospital_a", "facility": "hospital_a", "model": "hospital",
		"units": [["AMB-1", "ambulance", "garaged"], ["AMB-2", "ambulance", "garaged"]]},
	{"id": "HOSPITAL-B", "label": "Hospital B EMS", "landmark": "hospital_b", "facility": "hospital_b", "model": "hospital",
		"units": [["AMB-3", "ambulance", "garaged"]]},
	{"id": "FIRE-STATION", "label": "Fire Station 1", "landmark": "fire_hq", "facility": "fire_hq", "model": "large_b",
		"units": [["FIRE-1", "fire", "garaged"], ["FIRE-2", "fire", "garaged"]]},
	{"id": "TOW-YARD", "label": "Recovery & Tow Yard", "near": Vector2(0.78, 0.72),
		"units": [["TOW-1", "tow", "garaged"], ["TOW-2", "tow", "garaged"]]},
	{"id": "UTILITY-DEPOT", "label": "Water & Power Utility Depot", "near": Vector2(0.62, 0.2),
		"units": [["UTL-1", "utility", "garaged"], ["UTL-2", "utility", "garaged"]]},
	{"id": "SANITATION-DEPOT", "label": "Municipal Sanitation Depot", "near": Vector2(0.45, 0.82),
		"units": [["GRB-1", "garbage", "garaged"], ["GRB-2", "garbage", "garaged"]]},
]
