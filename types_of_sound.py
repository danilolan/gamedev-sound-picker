"""The kind of sound of a clip, as "Group/Kind", from its name and folders. Nothing moves on disk: the packs stay as
they were bought (licenses, references of the games), and the page shows them by kind.

A new kind is a line in RULES. The first rule that matches the clip's name wins; only then the folders are tried.
Each pattern is matched at the start of a word ("wave" finds "waves")."""
import re

GAME = "Already in the game"
OTHER = "Other/Unsorted"

# order matters: the specific before the general
RULES = [
    ("Music/Music and jingles", r"music(?! box)|jingle|stinger|fanfare|braam|bram\b"),
    ("Interface/Menu and buttons", r"ui\b|uimisc|interface|menu|notification|achievement|inventory"),
    ("Voice and people/Crowds", r"crowd|crwd|walla|applause|cheer|ambpubl"),
    ("Voice and people/Voice", r"vox|voice|vocal|announcer|speech|laugh|scream|shout|cough|sneeze"),
    ("Creatures/Monsters", r"crea|monster|orc|zombie|beast|dragon|undead|growl monster"),
    ("Animals/Birds", r"bird|gull|seagull|crow|owl|chicken|rooster|parrot|duck|anmlbird|pipit"),
    ("Animals/Insects and frogs", r"insect|cricket|frog|bee\b|bees\b|mosquito|fly buzz"),
    ("Animals/Other animals", r"anml|animal|dog|cat\b|wolf|bear\b|boar|deer|sheep|cow\b|pig\b|horse|rat\b|whale|dolphin|fish"),
    ("Weather/Thunder", r"thunder|thun\b|lightning"),
    ("Weather/Rain and hail", r"rain|hail|drizzle"),
    ("Weather/Wind", r"wind(?!ow| up)|gust|breeze"),
    ("Water/Sea and waves", r"wave|ocean|sea\b|surf\b|surfing|shore|beach|watrwave|tide"),
    ("Water/Splash and dive", r"splash|dive|plunge|swim|underwater"),
    ("Water/Streams and lakes", r"river|stream|waterfall|lake|creek|watrlap|lapping|slosh"),
    ("Water/Pour, drip and containers", r"water|watr|pour|drip|drop liquid|liquid|bottle fill|bubble|boil|gurgle"),
    ("Footsteps and movement/Footsteps", r"footstep"),
    ("Materials/Metal", r"chain"),
    ("Materials/Ice and snow", r"ice\b(?!.*(?:footstep|whoosh))|snow(?!.*(?:footstep|whoosh))"),
    ("Footsteps and movement/Footsteps", r"footstep|foot step|steps?\b|walk|run\b|jump|land\b|landing|feet|flip flop"),
    ("Footsteps and movement/Whoosh", r"whoosh|woosh|swoosh|swish|whsh"),
    ("Fire/Fire", r"fire(?!work)|flame|campfire|bonfire|crackl|torch|match strike|lighter|stove|matches|light catch"),
    ("Fire/Fireworks and explosions", r"firework|explosion|explode|blast"),
    ("Boat and vehicles/Boat and sails", r"boat|ship\b|sail|oar\b|paddle|anchor|hull|rudder|mast"),
    ("Boat and vehicles/Vehicles and aircraft", r"car\b|truck|train|airplane|plane\b|aero|motor|engine|vehic|quadcopter|bike|traffic"),
    ("Food and cooking/Eating and drinking", r"eat|bite|chew|drink|sip\b|gulp|swallow|burp"),
    ("Food and cooking/Cooking and kitchen", r"cook|fry|sizzl|chop|cut\b|cutting|slic|knife|pot\b|pan\b|kettle|plate|dish|cutlery|food|kitchen|peel"),
    ("Body/Breath, heart and body", r"breath|heart|body|stomach|yawn|snore|gasp|skin"),
    ("Doors and furniture/Doors and windows", r"door|gate|window|hatch|shutter"),
    ("Doors and furniture/Drawers, chests and furniture", r"drawer|chest|cabinet|cupboard|chair|table|bed\b|furniture|locker|lid\b"),
    ("Mechanisms/Locks and mechanisms", r"lock|latch|mech|gear|ratchet|crank|winch|clock|tick|switch|lever|plug|wire|button|click|machine|mach\b|appl"),
    ("Objects/Coins and money", r"coin|money|cash"),
    ("Objects/Paper, book and writing", r"paper|page|book|pencil|writ|scroll|map\b|letter"),
    ("Objects/Cloth and rope", r"cloth|fabric|rope|leather|bag\b|pouch|zip|flag|canvas|basket"),
    ("Materials/Wood", r"wood|plank|tree|branch|log\b|timber|bamboo|creak"),
    ("Materials/Stone, sand and earth", r"rock|stone|pebble|gravel|sand|dirt|soil|mud|dig\b|digging|shovel|brick"),
    ("Materials/Metal", r"metal|metl|chain|steel|iron|bell|anvil|hammer"),
    ("Materials/Glass and ceramic", r"glass|glas|bottle|ceramic|porcelain|jar\b"),
    ("Materials/Plants and leaves", r"leaf|leaves|grass|bush|plant|foliage|harvest"),
    ("Impacts and tools/Tools and crafting", r"tool|craft|saw\b|axe|drill|knapping|repair|build"),
    ("Impacts and tools/Hits and drops", r"impact|hit\b|drop|fall|crash|break|smash|thud|slam|bump|knock"),
    ("Impacts and tools/Weapons and combat", r"sword|gun|shot|weapon|arrow|bow\b|reload|punch|combat|armor|blade"),
    ("Objects/Small objects", r"can\b|vessel|tape|pills?\b|card|objects"),
    ("Ambience/Places", r"amb|ambien|room ?tone|forest|jungle|city|town|night|day\b|swmp"),
    ("Designed/Magic, sci-fi and synthetic", r"dsgn|magic|magshim|spell|scifi|sci fi|laser|synth|elec|radio|sbvr|glitch|power ?up|trailer|cartoon|alarm|boom"),
]
# Professional libraries start a name with a category code ("ANMLDog_...", "RAINConc_..."): it says more than any word.
UCS = {
    "ANML": "Animals/Other animals", "CREA": "Creatures/Monsters", "CRWD": "Voice and people/Crowds",
    "VOX": "Voice and people/Voice", "HMN": "Voice and people/Voice", "WHST": "Voice and people/Voice",
    "RAIN": "Weather/Rain and hail", "HAIL": "Weather/Rain and hail", "WIND": "Weather/Wind", "THUN": "Weather/Thunder",
    "FIRE": "Fire/Fire", "FRWK": "Fire/Fireworks and explosions", "EXPL": "Fire/Fireworks and explosions",
    "BOAT": "Boat and vehicles/Boat and sails", "VEH": "Boat and vehicles/Vehicles and aircraft",
    "TRN": "Boat and vehicles/Vehicles and aircraft", "AERO": "Boat and vehicles/Vehicles and aircraft",
    "UI": "Interface/Menu and buttons", "MUS": "Music/Music and jingles", "WHSH": "Footsteps and movement/Whoosh",
    "METL": "Materials/Metal", "WOOD": "Materials/Wood", "PAPR": "Objects/Paper, book and writing",
    "DOOR": "Doors and furniture/Doors and windows", "CLOCK": "Mechanisms/Locks and mechanisms",
    "MACH": "Mechanisms/Locks and mechanisms", "MECH": "Mechanisms/Locks and mechanisms",
    "COM": "Mechanisms/Locks and mechanisms", "WEAP": "Impacts and tools/Weapons and combat",
    "FGHT": "Impacts and tools/Weapons and combat",
}
_UCS = re.compile(r"^(%s)(?:[A-Z][a-z]*)?_" % "|".join(sorted(UCS, key=len, reverse=True)))
_BIRD = re.compile(r"(?i)^anml\w*bird|gull|\bbird")
_COMPILED = [(kind, re.compile(rf"\b(?:{pattern})")) for kind, pattern in RULES]
_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def _words(text):
    return " ".join(re.findall(r"[a-z]+", _CAMEL.sub(" ", text).lower()))


def _match(text):
    for kind, pattern in _COMPILED:
        if pattern.search(text):
            return kind
    return None


def type_of(row):
    path = row["path"]
    if not path.startswith("Library/"):
        return f"{GAME}/{path.split('/')[2] if path.count('/') > 2 else 'Other'}"
    folders = path.split("/")[2:-1]          # without "Library" and the library's name
    code = _UCS.match(row["name"])
    if code:
        return "Animals/Birds" if code[1] == "ANML" and _BIRD.search(row["name"]) else UCS[code[1]]
    found = _match(_words(row["name"]))
    for folder in reversed(folders):         # the nearest folder says the most
        if found:
            break
        found = _match(_words(folder))
    return found or OTHER
