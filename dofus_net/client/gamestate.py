"""Decode the game-state messages pushed after character selection into a web-UI snapshot (see accounts.sample_character).

Message names are obfuscated and rotate every build (re-derive with tools/scan_connect.py):
  KSC  character info (3.8.2.5: kyd) {1: {1: character id, 2: {1: level, 2: name, 5: {6: breed id}}}}
       Ported to 3.8: KSC, JOW, KRG, ISM and the inventory (see each decoder); IPE below is still the 3.7 one.
  KRG  characteristics {1: {1: [entry]}}; entry = {2: id (absent = 0), <value>} with the value a one-field sub-message
       under field 1, 3 or 5 (empty = 0). Ids = the game's CharacteristicData ids (1 = AP, 23 = MP, 0 = hit points...).
  IRL  (3.8.2.5: iuf) the whole inventory {1: [{1: position, 2: {2: [{2: value, 8: effect id}], 4: unique id, 5: quantity, 6: item id}}],
       3: kamas}; position 63 = not equipped, absent = 0 (the amulet). IQX (iuu) = one item added later, same entry under field 1.
       IUV (iuv) = new quantity of a stack {2: {1: quantity, 2: unique id}}; IUZ (iuz) = pods {1: load, 2: maximum}; IUP (iup) = {1: kamas}.
  IPE  jobs {1: [{2: job id, 3: level}]}
  ISM  spell shortcut bar {1: [{2: {1: spell id}, 3: slot}]} (empty slots have no field 2): the character's usable spells.
       The class is in KSC; unlock levels would come from the static tables.
  JOW  current map {1: map id} (pushed on every map load; map ids resolve through gamedata.map_info). TENTATIVE: verified
       only against one capture (same id as the map of the actor list); confirm on a capture with a map change.
Names come from gamedata.py (tools/export_gamedata.py); without it ids are shown raw. Spells were not found in the
analysed capture (level-1 character): not decoded.
"""
import gamedata
from wire import parse

KSC, KRG, IRL, IQX, IPE, JOW, ISM = "kyd", "kwb", "iuf", "iuu", "ipe", "jrx", "iwr"
IUV, IUZ, IUP = "iuv", "iuz", "iup"
INVENTORY = {IRL, IQX, IUV, IUZ, IUP}
KNOWN = {0: ("Vie", "Points de vie (base)"), 1: ("Points", "PA"), 23: ("Points", "PM"),   # fallback without gamedata
         26: ("Points", "Invocations"), 48: ("Vie", "Prospection")}
NOT_EQUIPPED = 63
BASE_JOB = 1


def _signed(v):
    return v - (1 << 64) if v >= 1 << 63 else v


def _value(sub):
    """First varint found in a (possibly nested) sub-message; None if empty."""
    try: items = parse(sub)
    except (ValueError, IndexError): return None
    for _f, v in items:
        if isinstance(v, int): return _signed(v)
        if isinstance(v, bytes) and v:
            r = _value(v)
            if r is not None: return r
    return None


def _entries(body):
    """KRG body {3: {6: [entry]}} -> (characteristic id, container field, {field: value}); entry = {5: id (absent = 0), <container>}."""
    for f, inner in parse(body):
        if f != 3 or not isinstance(inner, bytes): continue
        for f2, entry in parse(inner):
            if f2 != 6: continue
            items = parse(entry)
            cid = next((v for f3, v in items if f3 == 5 and isinstance(v, int)), 0)
            for f3, v in items:
                if f3 in (2, 3, 4) and isinstance(v, bytes): yield cid, f3, {g: _signed(x) for g, x in parse(v) if isinstance(x, int)}


def characteristics(body):
    """KRG body -> {characteristic id: value} (empty entries are omitted). Containers: 2 = AP / MP (7 = maximum), 3 = {1: value},
    4 = {3: base, 6: equipment bonus}. Life (0) gets the vitality (11) added: it is the maximum life."""
    out = {}
    for cid, kind, e in _entries(body):
        if not e: continue
        out[cid] = e.get(7, 0) if kind == 2 else e.get(1, 0) if kind == 3 else e.get(3, 0) + e.get(6, 0)
    if 0 in out: out[0] += out.get(11, 0)
    return out


def base_characteristics(body):
    """KRG body -> {characteristic id: base value} (without the equipment bonus). The unspent capital points (id 3) are a base value too."""
    return {cid: e.get(7, 0) if kind == 2 else e.get(3, 0) for cid, kind, e in _entries(body) if kind != 3}


def selection(body):
    """KSC body -> (character id, name) or (None, None)."""
    try:
        sub = next(v for f, v in parse(body) if f == 1)
        cid = next((v for f, v in parse(sub) if f == 1 and isinstance(v, int)), None)
        info = next((v for f, v in parse(sub) if f == 2), b"")
        name = next((v.decode("utf-8", "replace") for f, v in parse(info) if f == 2 and isinstance(v, bytes)), None)
        return cid, name
    except (StopIteration, ValueError, IndexError):
        return None, None


def level_of(body):
    """KSC body -> the character's level (1.2.1) or None."""
    try:
        e = next(v for f, v in parse(body) if f == 1 and isinstance(v, bytes))
        c = next(v for f, v in parse(e) if f == 2 and isinstance(v, bytes))
        return next((v for f, v in parse(c) if f == 1 and isinstance(v, int)), None)
    except (StopIteration, ValueError, IndexError): return None


def breed_of(body):
    """KSC body -> breed id or None."""
    try:
        sub = next(v for f, v in parse(body) if f == 1)
        info = next(v for f, v in parse(sub) if f == 2)
        five = next(v for f, v in parse(info) if f == 5)
        return next((v for f, v in parse(five) if f == 6 and isinstance(v, int)), None)
    except (StopIteration, ValueError, IndexError):
        return None


def shortcut_spells(body, field=3):
    """ISM body {3: [{4: slot, 5: {1: spell id}}]} (field 2 in the fight's spell list) -> [(slot, spell id)]."""
    out = []
    for f, v in parse(body):
        if f != field or not isinstance(v, bytes): continue
        e = {f2: v2 for f2, v2 in parse(v)}
        if isinstance(e.get(5), bytes):
            sid = next((v3 for f3, v3 in parse(e[5]) if f3 == 1 and isinstance(v3, int)), None)
            if sid: out.append((e.get(4, 0), sid))
    return out


def _spell_view(sid):
    sp = gamedata.get("spells", sid)
    levels = [gamedata.get("spell_levels", lv) for lv in (sp or {}).get("levels", [])]
    lv = min((x for x in levels if x), key=lambda x: x["grade"], default=None)
    return {"name": sp["name"] if sp and sp["name"] else f"Sort #{sid}", "level": lv["grade"] if lv else None,
            "ap": lv["ap"] if lv else None, "range": f"{lv['min_range']}-{lv['range']}" if lv else "",
            "cooldown": lv["cooldown"] if lv else None, "element": "", "desc": (sp or {}).get("desc") or ""}


def _item(entry):
    """One inventory entry {1: position, 2: item} -> {gid, uid, qty, position, effects: [(effect id, value)]}."""
    pos, sub = 0, b""      # protobuf leaves out a position equal to 0: the amulet slot
    for f, v in parse(entry):
        if f == 1 and isinstance(v, int): pos = v
        elif f == 2 and isinstance(v, bytes): sub = v
    it = {"gid": None, "uid": None, "qty": 1, "position": pos, "effects": []}
    for f, v in parse(sub):
        if f == 6 and isinstance(v, int): it["gid"] = v
        elif f == 4 and isinstance(v, int): it["uid"] = v
        elif f == 5 and isinstance(v, int): it["qty"] = v
        elif f == 2 and isinstance(v, bytes):
            e = {f2: v2 for f2, v2 in parse(v)}
            it["effects"].append((e.get(8), _signed(e[2]) if isinstance(e.get(2), int) else None))
    return it


def inventory_items(body):
    """IRL or IQX body -> list of raw items."""
    return [_item(v) for f, v in parse(body) if f == 1 and isinstance(v, bytes)]


def _ints(body, field=None):
    """The varint fields of a message (or of its sub-message `field`) as a dict."""
    if field is not None: body = next((v for f, v in parse(body) if f == field and isinstance(v, bytes)), b"")
    return {f: v for f, v in parse(body) if isinstance(v, int)}


def stack_quantity(body):
    """IUV body -> (stack uid, new quantity) or None."""
    e = _ints(body, 2)
    return (e[2], e.get(1, 0)) if 2 in e else None


def pods(body):
    """IUZ body -> (load, maximum)."""
    e = _ints(body)
    return e.get(1, 0), e.get(2, 0)


def kamas(body):
    """IUP body, or the IRL body -> kamas."""
    e = _ints(body)      # the entries of IRL are not varints: only the kamas remain
    return e.get(3, e.get(1, 0))


def jobs(body):
    out = []
    for f, v in parse(body):
        if f != 1 or not isinstance(v, bytes): continue
        e = {f2: v2 for f2, v2 in parse(v)}
        if isinstance(e.get(2), int): out.append((e[2], e.get(3, 1)))
    return out


EQUIPMENT_TYPES = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 16, 17, 18, 19, 20, 21, 22, 23, 82, 114, 121, 151, 164, 169}      # worn / wielded
QUEST_TYPES = {25, 80, 84, 126, 127, 128, 132, 133, 136, 137, 139, 140, 141, 142, 143, 144, 146, 147, 149, 150, 155}                                                                                 # documents, mission items, keys, quest tokens
CONSUMABLE_TYPES = {12, 13, 28, 29, 30, 33, 37, 42, 43, 49, 69, 75, 76, 79, 94, 165, 173}                                 # potions, food, scrolls, usable items


def item_category(type_id):
    """Inventory tab an item type belongs to: equipement / consommable / quete / ressource (everything else)."""
    return ("equipement" if type_id in EQUIPMENT_TYPES else "quete" if type_id in QUEST_TYPES
            else "consommable" if type_id in CONSUMABLE_TYPES else "ressource")


def _item_view(it):
    meta = gamedata.get("items", it["gid"])
    stats = []
    for eid, val in it["effects"]:
        txt = gamedata.effect_text(eid, val) if val is not None else gamedata.get("effects", eid)
        if txt: stats.append(txt)
    return {"name": meta["name"] if meta else f"Objet #{it['gid']}",
            "type": (gamedata.get("item_types", meta["type"]) if meta else None) or "",
            "level": meta["level"] if meta else None, "qty": it["qty"], "cat": item_category(meta["type"]) if meta else "ressource",
            "equipped": it["position"] not in (None, NOT_EQUIPPED), "stats": stats}


def _characteristic_groups(stats):
    cats = {1: "Vie"}
    groups = {}
    for k, v in sorted(stats.items(), key=lambda kv: (gamedata.get("characteristics", kv[0]) or {}).get("category", 99)):
        meta = gamedata.get("characteristics", k)
        if meta and meta["name"]:
            c = meta["category"]
            g = cats.get(c) or gamedata.get("characteristic_categories", c) or "Autres"
            label = meta["name"]
        else:
            g, label = KNOWN.get(k, ("Autres (id brut)", f"#{k}"))
        group = groups.setdefault(g, {})
        group[label if label not in group else f"{label} (#{k})"] = str(v)
    return groups


def snapshot(messages, host=None):
    """messages: iterable of (type name, body). The LAST krg wins (the server re-sends it after entering the map)."""
    cid = name = stats = job_list = None; job_xp = {}
    items = {}; map_ids = []; breed = None; spell_slots = None; money = None
    for t, body in messages:
        try:
            if t == KSC: cid, name = selection(body); breed = breed_of(body)
            elif t == KRG: stats = characteristics(body)
            elif t in (IRL, IQX):
                if t == IRL: items = {}; money = kamas(body)
                for it in inventory_items(body): items[it["uid"] if it["uid"] is not None else len(items)] = it
            elif t == IUV:
                sq = stack_quantity(body)
                if sq and sq[0] in items: items[sq[0]]["qty"] = sq[1]
            elif t == IUP: money = kamas(body)
            elif t == IPE: job_list = jobs(body)
            elif t == "ipz":      # experience of a job (harvest / craft); the latest per job wins
                import gamejobs
                x = gamejobs.job_xp(body)
                if x: job_xp[x["job"]] = x
            elif t == ISM:
                sl = shortcut_spells(body)
                if sl: spell_slots = sl
            elif t == JOW:
                mid = next((v for f, v in parse(body) if f == 1 and isinstance(v, int)), None)
                if mid and (not map_ids or map_ids[-1] != mid): map_ids.append(mid)
        except (ValueError, IndexError):
            continue
    snap = {"character": {}}
    if name: snap["character"]["name"] = name
    if money is not None: snap["character"]["kamas"] = money
    if cid: snap["character"]["id"] = cid
    if breed: snap["character"]["breed"] = gamedata.get("breeds", breed) or f"Classe #{breed}"
    if host and host.startswith("dofus2-ga-"): snap["character"]["server"] = host.split("-")[2].split(".")[0].capitalize()
    if stats: snap["characteristics"] = _characteristic_groups(stats)
    if items: snap["inventory"] = {"items": [_item_view(it) for it in items.values()]}
    pos = gamedata.map_info(map_ids[-1]) if map_ids else None
    if pos:
        snap["position"] = pos
        pos["exits"] = {d: {k: i[k] for k in ("x", "y", "map_id", "subarea") } for d, mid in gamedata.neighbours(pos["map_id"]).items()
                        if (i := gamedata.map_info(mid))}
        snap["maps"] = gamedata.area_maps(pos["map_id"])
        snap["trail"] = [{"x": m["x"], "y": m["y"]} for m in map(gamedata.map_info, map_ids[:-1]) if m]
    elif map_ids: snap["position"] = {"map_id": map_ids[-1]}
    if spell_slots: snap["spells"] = [_spell_view(sid) for _slot, sid in sorted(spell_slots)]
    if job_list:
        import gamejobs
        def job_view(j, lvl):
            v = {"name": gamedata.get("jobs", j) or f"Métier #{j}", "level": lvl}
            x = job_xp.get(j)
            if x:
                v["level"] = gamejobs.level_of(x["floor"], lvl)
                v.update(xp=x["xp"], xp_floor=x["floor"], xp_next=x["next"])
                if x["next"] and x["next"] > x["floor"]: v["xp_pct"] = round(100 * (x["xp"] - x["floor"]) / (x["next"] - x["floor"]))
            return v
        snap["jobs"] = [job_view(j, lvl) for j, lvl in job_list if j != BASE_JOB]
    return snap
