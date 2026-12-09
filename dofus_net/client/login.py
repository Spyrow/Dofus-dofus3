"""Two-step login, as observed in a full capture (tools/scan_connect.py), build 3.8.2.5.
1. connection server (dofus2-co-production:5555, plain protobuf, no Any wrapper): game token + device hash
   -> account info, then 'select server' -> one-shot ticket + game server host.
2. game server (Any-wrapped): ksq(lang, ticket) -> ... ktm/mkm -> kxf -> ktp(DH, request id 2) -> ... kyd, jxw.
   Optionally kyn(character id) to enter the character (the server then pushes the whole game state).
Close the real game first (a second session on the same account kicks the first)."""
import sys, os, re
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wire import *
from get_token import fetch_token
from dh import make_kod
import shield
# obfuscated names, valid for the analysed build only: re-derive with tools/scan_connect.py after each update
# connection phase, ported to 3.8.2.5 (the constants keep their 3.7 names, the values are the 3.8 ones)
KNC, MEQ, KSJ, KSC, JPX, KOD, KTA = "ksq", "mkm", "kxf", "kyd", "jxw", "ktp", "kyn"
MAF, LNT, IZN, JOW, KJT, JPE = "maf", "lto", "jcw", "jrx", "kpx", "jsq"   # end of the selection burst / the client's answer / world may be loaded / map to load / map loaded (x2)
KNE = "ksp"   # keep-alive {2: 1}
# movement, dialogs, quests and interactive elements, ported to 3.8.2.5
JOK, JNY, JOC, JNZ = "jsr", "jsn", "jsx", "jsc"   # move {2: map id, 3: path keys} / movement done / change map {2: neighbour id} / an actor's path {3: actor, 6: cells}
JNJ, JNS = "jrj", "jsh"   # map content {8: resources, 9: elements, 11: map id, 14: actors} / one actor arriving {1: entry}
ITZ = "ixg"   # use an interactive element {1: element id, 3: skill}
KIQ = "knk"   # close the open interface
ILT, IKY = "ipe", "ipq"   # talk to an NPC {1: actor, 3: map, 4: action} / choose a dialog reply {1: reply id}
ILX, ILF, KIS = "iow", "ipd", "knq"   # dialog opened {2: map, 3: actor} / next step {1: [{3: reply id}], 2: message id} / dialog closed
ICA, ICJ, ICB = "idx", "idn", "iej"   # quest lists at login / quest state / quest changed {1: quest id}
IBJ, IBV = "iey", "iec"   # quest state request {1: quest id} (answered by icj while the quest is active) / refresh after a change {1: -1, 2: quest id}

def jok(keys, map_id): return f_varint(2, map_id) + f_bytes(3, keys)
def itz(skill, element): return f_varint(1, element) + (f_varint(3, skill) if skill else b"")   # protobuf omits a zero skill id
def ilt(action, map_id, actor): return f_varint(1, actor) + f_varint(3, map_id) + f_varint(4, action)
def ibv(quest_id): return f_varint(1, -1) + f_varint(2, quest_id)

# fights, ported to 3.8.2.5
HMS, IGK, JXJ, JSR, JWO, JTD, JST = "hpx", "ikb", "kct", "jtw", "kax", "jyg", "jxx"   # attack a group {1: actor} / placement / ready {1: 1} / cast {2: cell, 3: spell} / end turn / turn-ready {1: 1} / ack {1: 1, 2: id}
JUO, JWJ, JVJ, JTE, JUG, JQH, JSY, JTK, JSQ = "kaa", "jyx", "jza", "jzw", "jzz", "jxb", "jxf", "jzi", "jwy"   # fighters {2: [entry]} / fighter {2: entry} / turn start {7: actor} / my turn may be played / sequence boundary / sequence start / sequence end {1: type, 2: id, 3: actor} / stat change / action {38: action id, 9: source}
JXI, JWP = "kdg", "jyd"   # fight start (placement) / fight end (results)
KPW = "kpw"   # sent before a map load: {1: 1} = the map is a fight map
LOF = "luc"   # text message {4: id, 3: [arguments]} (170 = not enough action points)

def hms(actor): return f_varint(1, actor)
def cast(spell, cell): return f_varint(2, cell) + f_varint(3, spell)
def jst(seq_id): return f_varint(1, 1) + f_varint(2, seq_id)

# reconnection of a character still held in a fight: the server announces it (kxa) after the character list, the client selects it (kta) and adds ksu;
# the selection burst then ends with lwj (no maf / izn), and the fight map is acknowledged by igk + kjt
KSK, KSU, LWJ = "kxa", "kwx", "lwj"
KTM = "ktm"   # normally followed by mkm (answered by kxf); without mkm the client sends kxf anyway
JVL = "jzj"   # sent when a fight starts: {1: [{3: spell id}], 2: shortcut bar [{4: slot, 5: {1: spell id}}]}; at a reconnection the usual bar (iwr) is empty
SENDABLE = {JOK, JNY, JOC, ITZ, KIQ, ILT, IKY, IBJ, IBV, HMS, IGK, KJT, JXJ, JSR, JWO, JTD, JST}        # gamesession.py refuses to send anything else until it is ported
HANDLED = {JNJ, JNS, JNZ, ILX, ILF, KIS, ICA, ICJ, ICB, JUO, JWJ, JVJ, JTE, JUG, JQH, JSY, JTK, JSQ, JXI, JWP, LOF, JVL}         # server messages (besides gamestate's) whose 3.8 layout gamesession.py reads
GAME_ACTIONS_PORTED = False   # jobs, bank, market, inventory, boost, achievements, challenges: still 3.7 (some of those names now mean something else)
ITX = "3.7:itx"   # an interactive element's skills changed: a quest adds an "examine" skill to it
IBG = "3.7:ibg"   # objective done (the quest state that follows still updates the objectives)
# requests the real client sends once the character is selected; kpf = world loaded, the server then pushes the map
LOK, LPJ = "lty", "lvi"   # the server's time-sync ({1: 60, 2: server time ms}) / the real client's empty answer, sent after the one that follows kpf; unanswered, the server repeats it every 5 s and hangs up after ~7 min
LTP, LTX = "ltp", "ltx"   # 3.8: the server asks (empty), the real client answers {1: number} within 50 ms (200, 400 and 147 seen in captures, meaning unknown)
READY = [("kqq", b""), ("kqd", b""), ("kqv", b""), ("kqy", b""), ("kql", b""),
         ("jjh", f_varint(1, 3)), ("jjh", b""), ("jgm", b""), ("kpf", b""), ("kio", b"")]

HOST, PORT = "dofus2-co-production.ankama-games.com", 5555
CLIENT_VERSION = "3.8.2.5"
SERVER_ID = 291     # id sent in the 'select server' request in the capture (ticket host: dofus2-ga-imagiro)

KTB, KSP, KRU, KSL, KSN = "ktb", "ksp", "kru", "ksl", "ksn"   # random name request / the name offered / create the character / select it after the creation / name refused
# what the capture of a creation sent: breed 11, a sex, a head, the colours (packed varints) -- override with GameSession.create_cfg
DEFAULT_CREATE = {"breed": 11, "sex": 1, "head": 173, "f7": 27, "colors": bytes.fromhex("8e80b902fadfe206a8b89305ede69205a6a5cb07aab08d02")}

def _characters(body):
    """kyd body {1: [{1: character id, 2: {1: level, 2: name, ..}}]} -> [(character id, name)]"""
    out = []
    for f, v in parse(body):
        if f == 1 and isinstance(v, bytes):
            cid = _field_varint(v, 1); sub = _field(v, 2)
            name = _field(sub, 2) if isinstance(sub, bytes) else None
            out.append((cid, name.decode("utf-8", "replace") if isinstance(name, bytes) else name))
    return out

def _kru(name, cfg):
    return request(KRU, f_bytes(1, f_bytes(2, name) + f_varint(3, cfg["sex"]) + f_varint(4, cfg["breed"]) + f_varint(5, cfg["head"]) + f_varint(7, cfg["f7"]) + f_bytes(8, cfg["colors"])))

def _field(body, num):
    return next((v for f, v in parse(body) if f == num), None)

def connection_step(token, device_hash, server_id=SERVER_ID):
    """-> (ticket, game_host). device_hash: 64 hex chars (the capture shows an upper-case sha256)."""
    c = GameConn(HOST, PORT)
    auth = f_bytes(1, f_bytes(1, "0") + f_bytes(3, f_bytes(1, device_hash.upper()) + f_bytes(3, f_bytes(1, token) + f_bytes(2, b"")) + f_bytes(5, CLIENT_VERSION)))
    c.send(auth)
    r = c.recv_frame()
    if _field(r, 2) is None: raise SystemExit("connection server refused the auth step (device hash / token?)")
    c.send(f_bytes(1, f_bytes(1, "1") + f_bytes(4, f_varint(1, server_id))))   # request id "1"
    r = _field(c.recv_frame(), 2) or sys.exit("no server-selection reply")
    sel = _field(_field(r, 4) or sys.exit("le serveur n'a pas donné de ticket (serveur en maintenance, complet, ou personnage déjà connecté ailleurs ?)"), 1)
    if sel is None: sys.exit("le serveur n'a pas donné de ticket (serveur en maintenance, complet, ou personnage déjà connecté ailleurs ?)")
    ticket, host = _field(sel, 1).decode(), _field(sel, 2).decode()
    c.s.close()
    return ticket, host

def game_step(ticket, host, enter=False, idle=15, collect=None, quiet=False, enter_map=False, max_seconds=None,
              stop=None, heartbeat=0, on_message=None, log=None, on_ready=None, create=None):
    """Handshake (+ character selection if enter). collect: list that receives every (type, body) the server pushes;
    on_message(type, body) is called for each one. enter_map: after the selection burst, send the client's READY requests
    so the server also pushes the current map (jow). heartbeat: send the client's keep-alive (kne) every N seconds.
    log(level, text): connection/action journal. Returns the connection once `stop` is set, the server has been silent
    for `idle` seconds (None = never), closed it, or max_seconds elapsed."""
    import socket, time
    log = log or (lambda level, text: None)
    t0 = last_rx = last_hb = time.time()
    log("info", f"Connexion au serveur de jeu {host}:{PORT}")
    c = GameConn(host, PORT); c.s.settimeout(1.0)
    if on_ready: on_ready(c)
    c.send(request(KNC, f_bytes(1, "fr") + f_bytes(3, ticket))); log("action", f"→ {KNC} (ticket)")
    if create is not None and not create.get("done"): log("warn", "création de personnage pas encore portée en 3.8 : ignorée"); create = None
    world_loaded = False; lpj_sent = 0; char_id = None; sent_kod = False; first_jow = True; pending_jow = None; fight_map = False; in_fight_login = False; creating = None; name_tries = 0; created_name = None
    ktm_at = None   # ktm seen, mkm not yet: a character held in a fight gets no mkm, the client then goes on by itself
    while True:
        now = time.time()
        if pending_jow and now - pending_jow[1] >= 1.2:      # capture of a reconnection inside a fight: the client waits ~1.9 s, then igk + kjt (no jpe) and the server pushes the fight state
            mid = pending_jow[0]; pending_jow = None
            if fight_map: c.send(request(IGK)); c.send(request(KJT, f_varint(1, mid))); log("action", f"→ carte de combat {mid} chargée : reprise du combat")
            else: c.send(request(KJT, f_varint(1, mid))); c.send(request(JPE, f_varint(1, mid))); log("action", f"→ carte {mid} chargée ({KJT} + {JPE})")
        if ktm_at and now - ktm_at >= 1.0: ktm_at = None; c.send(request(KSJ)); log("action", f"→ {KSJ}")
        if (stop is not None and stop.is_set()) or (max_seconds and now - t0 > max_seconds): break
        if heartbeat and now - last_hb >= heartbeat: c.send(request(KNE, f_varint(2, 1))); last_hb = now
        try: t, body = c.recv_message()
        except socket.timeout:
            if idle and time.time() - last_rx > idle:
                if not quiet: print("recv: idle")
                break
            continue
        except Exception as e:
            log("warn", f"Connexion fermée : {e} (ouverte depuis {time.time() - t0:.0f} s, dernier message du serveur il y a {time.time() - last_rx:.1f} s)")
            if not quiet: print("recv:", e)
            break
        last_rx = time.time()
        if collect is not None: collect.append((t, body))
        if on_message: on_message(t, body)
        if not quiet: print(t, len(body))
        if t == LOK and world_loaded:
            c.send(request(LPJ)); lpj_sent += 1
            log("action", f"→ {LPJ} (réponse au {LOK} n° {lpj_sent}, connexion ouverte depuis {time.time() - t0:.0f} s)")
        if t == LTP:
            c.send(request(LTX, f_varint(1, 200)))
            log("action", f"→ {LTX} (réponse au {LTP}, connexion ouverte depuis {time.time() - t0:.0f} s)")
        if t == MAF and enter: c.send(request(LNT, f_varint(1, 1))); log("action", f"→ {LNT}")
        if enter_map and enter and (t == IZN or (t == LWJ and in_fight_login and not world_loaded)):
            for name, b in READY: c.send(request(name, b))
            if in_fight_login: c.send(request(LNT, f_varint(1, 1)))
            world_loaded = True
            log("action", "→ requêtes « monde chargé »")
        elif t == JOW and enter_map:   # ack the map load like the client (kjt + jpe)
            mid = next((v for f, v in parse(body) if f == 1 and isinstance(v, int)), None)
            if mid and first_jow: first_jow = False; pending_jow = (mid, time.time())      # the login map: wait a moment, like the client
            elif mid and not fight_map: c.send(request(KJT, f_varint(1, mid))); c.send(request(JPE, f_varint(1, mid))); log("action", f"→ carte {mid} chargée ({KJT} + {JPE})")
        if t == KPW: fight_map = bool(_field_varint(body, 1))      # a fight map is acknowledged by fightbot (igk + kjt, no jpe)
        if t == KTM: ktm_at = time.time()
        if t == MEQ: ktm_at = None; c.send(request(KSJ)); log("action", f"→ {KSJ}")
        elif t == KSP and creating == "name":      # {1: random name}
            created_name = _field(body, 1); created_name = created_name.decode() if isinstance(created_name, bytes) else created_name
            c.send(_kru(created_name, create)); creating = "sent"; create["done"] = True; log("action", f"→ kru (création du personnage « {created_name} »)")
        elif t == KSN and creating == "sent" and body:      # name refused (a bodyless ksn is just part of the success burst): ask for another one
            name_tries += 1
            if name_tries > 5: log("error", "création du personnage : nom refusé 5 fois"); break
            creating = "name"; c.send(request(KTB)); log("warn", "nom refusé : nouveau nom aléatoire")
        elif t == KSK and enter and char_id and not in_fight_login:    # the character is still held in a fight
            in_fight_login = True
            if not sent_kod: kod, _a = make_kod(); c.send(request(KOD, f_bytes(1, kod), req_id=2)); sent_kod = True
            c.send(request(KTA, f_varint(1, char_id))); c.send(request(KSU)); log("action", f"→ {KTA} + {KSU} (reprise du personnage {char_id} en combat)")
        elif t == KSC:   # {1: {1: character id, ...}}
            sub = _field(body, 1)
            if sub is not None: char_id = _field_varint(sub, 1)
            chars = _characters(body)
            if create is not None and not create.get("done") and creating is None:     # a character was asked for: create it like the client (random name, then kru)
                creating = "after_kod" if not sent_kod else "name"      # the name request goes out after the DH exchange (kod), as the client does
                if creating == "name": c.send(request(KTB)); log("action", "→ ktb (nom aléatoire pour le nouveau personnage)")
            elif creating == "sent" and chars:      # the creation worked: the client then selects the new character with ksl
                cid = next((i for i, n in chars if n == created_name), chars[0][0]); char_id = cid; creating = "done"
                c.send(request(KSL, f_varint(1, cid) + f_varint(3, 1))); log("action", f"→ ksl (sélection du personnage créé {cid})")
        elif t == JPX and not sent_kod:
            kod, _a = make_kod(); c.send(request(KOD, f_bytes(1, kod), req_id=2)); sent_kod = True; log("action", f"→ {KOD} (échange DH)")
            if creating == "after_kod": creating = "name"; c.send(request(KTB)); log("action", "→ ktb (nom aléatoire pour le nouveau personnage, après kod)")
            if enter and char_id and not in_fight_login and not (create is not None and not create.get("done")): c.send(request(KTA, f_varint(1, char_id))); log("action", f"→ {KTA} (sélection du personnage {char_id})")
    return c

def _field_varint(body, num):
    return next((v for f, v in parse(body) if f == num and isinstance(v, int)), None)

def main(token=None, enter=False):
    token = token or fetch_token()   # 36-char game token, dashes kept
    cert_id, cert_hash = shield.certificate_args()
    if not cert_hash: raise SystemExit("no Shield certificate: run shield.py request / validate first")
    ticket, host = connection_step(token, cert_hash)
    print("ticket length:", len(ticket), "game host:", host)   # never print the ticket itself
    game_step(ticket, host, enter)

if __name__ == "__main__":
    main(enter="--enter" in sys.argv)
