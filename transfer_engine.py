import json
import math
import time
from geopy.geocoders import Nominatim
from ortools.constraint_solver import routing_enums_pb2
from ortools.constraint_solver import pywrapcp

# --- 1. GEO-CODING SETUP ---
# We use OpenStreetMap (Nominatim). It requires a unique "user_agent" name.
geolocator = Nominatim(user_agent="mission_transfer_planner_v1")

# We use a simple cache so we don't look up the same city 50 times
location_cache = {}

def get_coords_from_address(address_str):
    """
    Asks the internet for the Lat/Lng of an address string.
    """
    if not address_str or len(address_str) < 5: 
        return (39.95, -75.16) # Default (Philly) if empty

    # Check Cache first
    if address_str in location_cache:
        return location_cache[address_str]

    try:
        print(f"      🔎 Looking up: {address_str}...")
        location = geolocator.geocode(address_str)
        if location:
            coords = (location.latitude, location.longitude)
            location_cache[address_str] = coords # Save for later
            time.sleep(1) # Respect OpenStreetMap rate limit (1 sec pause)
            return coords
    except Exception as e:
        print(f"      ⚠️ Geocoding error: {e}")
    
    return (39.95, -75.16) # Fallback

def get_coords_smart(area_data):
    """
    Smart extraction: JSON -> House Address -> Internet Lookup
    """
    # 1. Try explicit JSON Coords
    if 'latitude' in area_data and 'longitude' in area_data:
        return (float(area_data['latitude']), float(area_data['longitude']))

    # 2. Try House Object Coords
    house = area_data.get('house', {})
    if 'latitude' in house and 'longitude' in house:
        return (float(house['latitude']), float(house['longitude']))

    # 3. Build an Address String for the Internet
    # We combine Address + City + State for best accuracy
    addr = house.get('address', "")
    city = house.get('city', "") or area_data.get('city', "")
    state = house.get('state', "") or "NJ" # Default to Mission State if missing
    
    full_address = f"{addr}, {city}, {state}"
    
    # If JSON has no address, try just the Area Name (e.g. "Cherry Hill II")
    if len(full_address) < 10:
        full_address = f"{area_data.get('areaName', '')}, {state}"

    # 4. Ask the Internet
    return get_coords_from_address(full_address)

def calculate_distance(coord1, coord2):
    lat1, lon1 = coord1
    lat2, lon2 = coord2
    if lat1 == lat2 and lon1 == lon2: return 0

    # Haversine Math
    R = 6371 
    dLat = math.radians(lat2 - lat1)
    dLon = math.radians(lon2 - lon1)
    a = math.sin(dLat/2) * math.sin(dLat/2) + \
        math.cos(math.radians(lat1)) * math.cos(math.radians(lat1)) * \
        math.sin(dLon/2) * math.sin(dLon/2)
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))
    dist_km = R * c
    
    # 50km/h average speed + 10 min buffer
    return int((dist_km / 50) * 60) + 10

# --- 2. DATA LOADING ---
FLEET_SPECS = { "RAV4HYBRID": 3, "MALIBU": 3, "SIENNA": 6, "DEFAULT": 3 }

def load_data():
    try:
        with open('missionaries.json', 'r') as f: roster = json.load(f)
        with open('areas.json', 'r') as f: areas = json.load(f)
    except FileNotFoundError: return [], {}

    area_map = {}
    for a in areas:
        # Don't lookup every area yet, only when needed (Lazy Loading)
        # We store the raw object to process later
        has_car = a.get('vehicle') is not None
        model = a['vehicle']['model'] if has_car else "DEFAULT"
        
        area_map[a['areaName']] = { 
            "raw_data": a,  # Keep raw data for lookup
            "has_car": has_car, 
            "passenger_capacity": FLEET_SPECS.get(model, FLEET_SPECS["DEFAULT"]) 
        }
    return roster, area_map

# --- 3. THE SOLVER ---
def solve_vrp_for_group(passengers, cars):
    if not passengers or not cars: return []
    
    assigned_routes = []
    unassigned_p = passengers.copy()
    available_cars = cars.copy()
    
    while unassigned_p and available_cars:
        target_person = unassigned_p[0]
        
        # FIND CLOSEST CAR
        best_car = None
        min_dist = 99999
        
        for car in available_cars:
            dist = calculate_distance(car['coords'], target_person['start_coords'])
            if dist < min_dist:
                min_dist = dist
                best_car = car
        
        if best_car:
            # Create Route
            route_passengers = [target_person]
            unassigned_p.remove(target_person)
            seats_left = best_car['capacity'] - 1
            
            # Fill remaining seats
            for other in unassigned_p[:]:
                if seats_left > 0:
                    dist_between = calculate_distance(target_person['start_coords'], other['start_coords'])
                    if dist_between < 45: # Max deviation
                        route_passengers.append(other)
                        unassigned_p.remove(other)
                        seats_left -= 1
            
            assigned_routes.append({
                "vehicle_origin": best_car['origin'],
                "passengers": route_passengers,
                "pickup_time": min_dist
            })
            available_cars.remove(best_car)
            
    return assigned_routes

# --- 4. MAIN HUB ---
def run_full_job(incoming_movers=None):
    full_roster, area_map = load_data()
    if not full_roster: return {"text": "❌ Error: Missing JSON.", "logs": []}
    if not incoming_movers: return {"text": "⚠️ No transfers found.", "logs": []}

    active_transfers = []
    
    print(f"   > Processing {len(incoming_movers)} movers with Live Geocoding...")

    # 1. PROCESS MOVERS (Lookup Coords NOW)
    for sheet_person in incoming_movers:
        sheet_name = sheet_person['name']
        dest_name = sheet_person['destination']
        
        # A. Resolve Destination Coords
        dest_coords = (39.95, -75.16)
        if dest_name in area_map:
            # Call Smart Lookup
            dest_coords = get_coords_smart(area_map[dest_name]['raw_data'])
        else:
            # Try looking up the raw string from the sheet
            dest_coords = get_coords_from_address(f"{dest_name}, NJ")

        # B. Resolve Start Coords
        for m in full_roster:
            json_name = f"{m['officialFirstName']} {m['officialLastName']}"
            if sheet_name.lower() in json_name.lower() or json_name.lower() in sheet_name.lower():
                current_area = m.get('area')
                
                # Get Start Coords from Area Map
                start_coords = (39.95, -75.16)
                if current_area in area_map:
                    start_coords = get_coords_smart(area_map[current_area]['raw_data'])
                
                gender = "SISTER" if m.get('missTypeCode') == "SISTER" else "ELDER"
                
                active_transfers.append({
                    "name": json_name, "gender": gender, 
                    "start": current_area, "start_coords": start_coords,
                    "end": dest_name, "end_coords": dest_coords
                })
                break

    # 2. PREPARE CARS (Only lookup cars that exist)
    elder_cars = []
    for k, v in area_map.items():
        if v['has_car']:
            # We assume for now we only need coordinates for cars if we might use them.
            # Ideally, we'd lookup all cars, but that takes time.
            # V1 Shortcut: Look it up.
            car_coords = get_coords_smart(v['raw_data'])
            elder_cars.append({
                "origin": k, "coords": car_coords, "capacity": v['passenger_capacity']
            })

    # 3. SOLVE
    elders = [t for t in active_transfers if t['gender'] == 'ELDER']
    elder_plan = solve_vrp_for_group(elders, elder_cars)
    
    # 4. REPORT
    report_text = f"📊 **OPTIMIZED PLAN (With Live Geocoding)**\n"
    log_data = []

    def process_plan(plan):
        nonlocal report_text
        for r in plan:
            veh = r['vehicle_origin']
            pickup_drive = r['pickup_time']
            report_text += f"**🚗 Vehicle from {veh}**\n"
            if pickup_drive > 15:
                report_text += f"   _(Car travels ~{pickup_drive} mins to pickup)_\n"
            
            # --- FIX IS HERE ---
            for p in r['passengers']:  # <--- Note the quotes around 'passengers'
                trip_time = calculate_distance(p['start_coords'], p['end_coords'])
                report_text += f"   • {p['name']} ({p['start']} ➝ {p['end']})\n"
                report_text += f"     ⏱️ Est Trip: {trip_time} mins\n"
                log_data.append({
                    "Missionary": p['name'], "Travel": f"{p['start']} ➝ {p['end']}",
                    "Plan": f"Ride w/ {veh} (Trip: {trip_time}m)"
                })