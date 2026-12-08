"""Learned map passages through interactive elements (doors, stairs, portals...).

The server decides where an element leads, so destinations are only known once a passage has been observed (capture of a real
session: tools/learn_doors.py, or one made through the UI). Stored in %APPDATA%/dofus_net/doors.json:
{from map id: [{"skill": itz.1, "element": itz.3, "cell": element cell or null, "to": map id reached}]}.
The element list of a map comes from the jnj message (field 7: {4: element model id, 5: {1: skill, 3: type}, 6: element id}); using one is
`itz {1: skill, 3: element}` -> jow."""
import json, os, shutil, threading
import knowledge, store
from wire import parse

PATH = knowledge.path("doors.json")   # shared by every character (versioned with the repo)
_OLD = os.path.join(os.path.dirname(store.PATH), "doors.json")   # earlier location (%APPDATA%): copied once
if not os.path.exists(PATH) and os.path.exists(_OLD):
    os.makedirs(knowledge.DIR, exist_ok=True); shutil.copyfile(_OLD, PATH)
_lock = threading.Lock()


def load():
    try:
        with open(PATH, encoding="utf8") as f: return {int(k): v for k, v in json.load(f).items()}
    except (OSError, ValueError): return {}


def record(frm, skill, element, cell, to, stand=None):
    """Remember that using `element` on map `frm` leads to map `to`; `stand` = the cell the player stood on to use it
    (the real client walks next to the element first). -> True if it was new."""
    if not frm or not to or frm == to: return False
    with _lock:
        d = load(); lst = d.setdefault(int(frm), [])
        for e in lst:
            if e["element"] == element:
                changed = e.get("to") != to or (cell is not None and e.get("cell") != cell) or (stand is not None and e.get("stand") != stand)
                e.update(skill=skill, cell=cell if cell is not None else e.get("cell"), to=to, stand=stand if stand is not None else e.get("stand"))
                break
        else: lst.append({"skill": skill, "element": element, "cell": cell, "to": to, "stand": stand}); changed = True
        before = len(lst); lst[:] = [e for e in lst if not (e.get("guess") and e.get("to") == to)]      # a real passage replaces the exit guessed from the arrival cell
        changed = changed or len(lst) != before
        if changed:
            os.makedirs(os.path.dirname(PATH), exist_ok=True)
            tmp = PATH + ".tmp"
            with open(tmp, "w", encoding="utf8") as f: json.dump({str(k): v for k, v in d.items()}, f, indent=1)
            os.replace(tmp, PATH)
        return changed


def record_guess(frm, cell, to):
    """Interior maps: we arrive next to the exit, so the cell we appeared on is a good first guess of the trigger cell back to `to`
    (flagged "guess" until a real passage confirms it). Nothing is added when a way back is already known. -> True if added."""
    if not frm or not to or frm == to: return False
    with _lock:
        d = load(); lst = d.setdefault(int(frm), [])
        if any(e.get("to") == to for e in lst): return False
        lst.append({"kind": "step", "guess": True, "element": None, "skill": None, "cell": cell, "to": to, "stand": None})
        os.makedirs(os.path.dirname(PATH), exist_ok=True)
        tmp = PATH + ".tmp"
        with open(tmp, "w", encoding="utf8") as f: json.dump({str(k): v for k, v in d.items()}, f, indent=1)
        os.replace(tmp, PATH)
        return True


def record_step(frm, cell, to):
    """A trigger cell: walking onto `cell` of map `frm` makes the server load map `to` (no itz / joc involved). -> True if new."""
    if not frm or not to or frm == to: return False
    with _lock:
        d = load(); lst = d.setdefault(int(frm), [])
        for e in lst:
            if e.get("kind") == "step" and e.get("cell") == cell:
                if e.get("to") == to and not e.get("guess"): return False
                e["to"] = to; e.pop("guess", None); break
        else: lst.append({"kind": "step", "element": None, "skill": None, "cell": cell, "to": to, "stand": None})
        lst[:] = [e for e in lst if not (e.get("guess") and e.get("to") == to)]      # the real trigger cell replaces any guess
        os.makedirs(os.path.dirname(PATH), exist_ok=True)
        tmp = PATH + ".tmp"
        with open(tmp, "w", encoding="utf8") as f: json.dump({str(k): v for k, v in d.items()}, f, indent=1)
        os.replace(tmp, PATH)
        return True


QUEST_SKILL_TYPE = 184      # the "examine" skill a quest adds to an element (the zaap has it next to its own use skill 114)


def _skill(entry):
    """Skill {4: id, 3: type} (3.8) of an element entry (jnj field 9, enabled skills in field 2). An element can carry several (a quest-only one next to its
    normal one): the quest skill wins, else the last one, as before."""
    skills = [dict(parse(x)) for f, x in parse(entry) if f == 2 and isinstance(x, bytes)]
    return next((s for s in skills if s.get(3) == QUEST_SKILL_TYPE), skills[-1] if skills else {})


def itx(body):
    """itx body -> (element id, skill, type) or None."""
    for f, v in parse(body):
        if f == 1 and isinstance(v, bytes):
            e = dict(parse(v)); s = _skill(v)
            if isinstance(e.get(6), int) and s.get(1): return e[6], s.get(1), s.get(3)
    return None


def elements(jnj_body):
    """jnj body -> {element id: {"skill": itz.1, "interactive": element model id (table `interactives`) or None, "type": skill type,
    "cell": None}}. The element's cell is NOT in this message (field 5.2 is not a cell)."""
    out = {}
    for f, v in parse(jnj_body):
        if f != 9 or not isinstance(v, bytes): continue
        e = dict(parse(v)); skill = _skill(v)
        model = e.get(6) if isinstance(e.get(6), int) and e.get(6) < 1 << 40 else None      # -1 (unsigned on the wire) = none
        if isinstance(e.get(5), int): out[e[5]] = {"skill": skill.get(4), "interactive": model, "type": skill.get(3), "cell": None}
    for f, v in parse(jnj_body):          # field 8: the resources of the map with their real cell {4: element id, 2: cell} (doors and workshops are not listed)
        if f == 8 and isinstance(v, bytes):
            e = dict(parse(v))
            if isinstance(e.get(4), int) and isinstance(e.get(2), int) and e[4] in out and 0 <= e[2] < 560: out[e[4]]["cell"] = e[2]
    return out


def from_map(frm):
    return load().get(int(frm), []) if frm else []
