#!/usr/bin/env python3
"""Break sbhelper.py / sbframe.c / sbc.c one way at a time and check the tests fail each time (about 40 minutes)."""

import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
PY = os.path.join(REPO, "helper", "sbhelper.py")
C = os.path.join(REPO, "sbframe.c")
SBC = os.path.join(REPO, "sbc.c")

MUTATIONS = [
    (PY, "crc init", "def crc16(data, crc=0xFFFF):", "def crc16(data, crc=0x0000):"),
    (PY, "CRC not checked", "if crc16(raw[:-2]) != (raw[-2] << 8 | raw[-1]):", "if False:"),
    (PY, "2B not stuffed", "STUFFED = (SYNC, ESC, PLUS)", "STUFFED = (SYNC, ESC)"),
    (PY, "raw 2B inside a frame kept", "            if b == PLUS:\n                self._abort()", "            if False:\n                self._abort()"),
    (PY, "A5 does not cut a frame", "                if self.buf:\n                    self._abort()", "                if False:\n                    self._abort()"),
    (PY, "bad escape accepted", "if b not in STUFFED:", "if False:"),
    (PY, "LEN not range-checked", "if len(self.buf) == 1 and not MIN_LEN <= b <= MAX_LEN:", "if False:"),
    (PY, "+++ not seen", "if self.plus_run == 3:", "if self.plus_run == 4:"),
    (PY, "name not stored", "                self.player.save(name)", "                pass"),
    (PY, "name not validated", "            if not NAME_RE.fullmatch(name):\n                log.info(\"SET_NAME %r refused\"",
     "            if not name:\n                log.info(\"SET_NAME %r refused\""),
    (PY, "stored name not upper-cased", "name = f.read().strip().upper()", "name = f.read().strip()"),
    (PY, "WELCOME seq not echoed", "encode(T_WELCOME, seq,", "encode(T_WELCOME, 0,"),
    (PY, "WELCOME without the name", "bytes([len(nb)]) + nb +", "bytes([0]) +"),
    (PY, "requests before HELLO served", "        if not call[\"hello\"]:", "        if False:"),
    (PY, "old Saturn accepted", "if ver < MIN_SATURN_VERSION:", "if False:"),
    (PY, "unknown types answered", "if ftype not in self.KNOWN:", "if False:"),
    (PY, "MY_GAME not recorded", "        self.game, self.title = game, _ascii(title)", "        pass"),
    (PY, "old call kept open", "            self._close(\"replaced by a new call\")", "            pass"),
    (PY, "env port ignored", "default=int(os.environ.get(\"SBHELPER_PORT\", \"20011\"))", "default=20011"),
    (PY, "matchmaker User-Agent not sent", "headers={\"User-Agent\": self.UA}", "headers={}"),
    (PY, "no matchmaker fallback", "    except ImportError as e:\n        log.info(\"matchmaker: netlink.py unusable",
     "    except KeyError as e:\n        log.info(\"matchmaker: netlink.py unusable"),
    (PY, "env player file ignored", "default=os.environ.get(\"SBHELPER_PLAYER_FILE\") or", "default=None or"),
    (PY, "loss threshold doubled", "if p.state == \"linked\" and now - p.last_rx > LOSS_S:",
     "if p.state == \"linked\" and now - p.last_rx > 2 * LOSS_S:"),
    (PY, "no keepalive", "p.next_info = self.clock() + INFO_S", "p.next_info = self.clock() + 100 * INFO_S"),
    (PY, "BYE not sent", "            self._send(D_BYE, bytes([reason]), p)", "            pass"),
    (PY, "BYE ignored", "            p.state, p.since = \"gone\", now\n", "            pass\n"),
    (PY, "first contact from any address", "            if c.addr == addr or (lan and", "            if True or (lan and"),
    (PY, "known peer linked again", "        if p is not None and p.state != \"gone\":\n            log.info(\"%s: new session",
     "        if False:\n            log.info(\"%s: new session"),
    (PY, "broadcast target not checked", "if target and (self.ext is None or target != self.ext[1]):", "if False:"),
    (PY, "no same-NAT fallback", "lan = opp[1] if opp[0] == ext[0] else 0", "lan = 0"),
    (PY, "HELLO not answered", "        self._hello(addr, h.n, n, key, first=h.pub is not None)", "        pass"),
    (PY, "known reported as new", "known = p.gen < self.find.gen", "known = False"),
    (PY, "lost not shown", "where = {\"lost\": W_LOST, \"gone\": W_GONE}.get(p.state, p.where)", "where = p.where"),
    (PY, "call end not away", "            self.links.set_local(where=W_AWAY, partner=NO_HID)", "            pass"),
    (PY, "changes wait for keepalive", "            if p.state in (\"linked\", \"lost\"):\n                self._info(p)",
     "            if False:\n                self._info(p)"),
    (PY, "drop keeps the peer", "            del self.peers[p.hid]\n            self._forget_recent(p.hid)\n            self.hung_up",
     "            p.state = p.state\n            self._forget_recent(p.hid)\n            self.hung_up"),
    (PY, "STUN port not unXORed", "^ (STUN_MAGIC >> 16)", "^ 0"),
    (PY, "old room 79", 'DEFAULT_ROOM = "-1"', 'DEFAULT_ROOM = "79"'),
    (PY, "wait reply not checked", 'return r.get("status") == "waiting for a match"', "return True"),
    (PY, "room ignored", "        room = room or self.room", "        room = \"00\""),
    (PY, "peer cap ignored", "        return len(self.active()) >= MAX_PEERS", "        return False"),
    (PY, "lost peer never comes back", "        if p.state == \"lost\" and dtype != D_BYE:\n            log.info(\"%s is back after %.1fs\", p.label(), now - p.since)\n            p.state, p.since = \"linked\", now\n            self._back(p)\n        if dtype",
     "        if False:\n            pass\n        if dtype"),
    (PY, "INFO not parsed", "        p.name, p.where, p.game, p.title, p.pick = name, where, game, title, pick", "        pass"),
    (PY, "match on one side's ready", "(p.where == W_SWITCHBOARD and self.hid in p.ready_for)", "(p.where == W_SWITCHBOARD)"),
    (PY, "GO epochs not checked", "if g and g[0] == game and g[2] == self.epoch and g[1] == p.epoch:", "if g and g[0] == game:"),
    (PY, "match across games", "if p is None or not self._they_ready(p) or p.game != game:",
     "if p is None or not self._they_ready(p):"),
    (PY, "both master", "master = (mine, self.hid) > (theirs, p.hid)", "master = True"),
    (PY, "seed not shared", "seed = mine if master else theirs", "seed = mine"),
    (PY, "START not answered on POLL", "            if start:\n                return encode(T_START",
     "            if False:\n                return encode(T_START"),
    (PY, "GO for another game accepted", "or pt.idx != idx or pt.game != game or", "or pt.idx != idx or"),
    (PY, "READY for another game accepted", "        if game != self.local[\"game\"]:\n            return E_OTHER_GAME",
     "        if False:\n            return E_OTHER_GAME"),
    (PY, "MY_GAME keeps ready", "                self.links.clear_ready(\"MY_GAME\")", "                pass"),
    (PY, "a repeated MY_GAME cancels an agreed start", "if self.links and not same:", "if self.links:"),
    (PY, "HELLO keeps ready", "                L.clear_ready(\"HELLO\", forget=ver < LOBBY_SATURN_VERSION)", "                pass"),
    (PY, "UNREADY ignored", "        self._set_ask(None, None)\n        self.clear_ready(\"UNREADY\")", "        pass"),
    (PY, "DATA from another peer relayed", "self.patch.pid == pid and self.patch.hid == p.hid else None",
     "self.patch.pid == pid else None"),
    (PY, "DATA not deduplicated", "            if q < target.rx_next:\n                continue",
     "            if False:\n                continue"),
    (PY, "no DATA history", "DATA_HISTORY = 5 ", "DATA_HISTORY = 1 "),
    (PY, "early bytes not held", "                pt.early += payload", "                pass"),
    (PY, "re-attach not seen in relay", "if any(t == T_HELLO for t, _, _ in c[\"hold_dec\"].feed(data)):", "if False:"),
    (PY, "held bytes never released", "        if c and c[\"hold\"] is not None and self.clock() >= c[\"hold_until\"]:\n            self._release(c)",
     "        if c and c[\"hold\"] is not None and self.clock() >= c[\"hold_until\"]:\n            pass"),
    (PY, "GO retry relayed as game data", "if now < c[\"go_until\"] and any(", "if False and any("),
    (PY, "peer loss ends nothing", "                    self.hold_patch(\"peer lost\", hang_up=True, lost=True)\n",
     "                    pass\n"),
    (PY, "peer loss does not drop our call", "self.hold_patch(\"peer lost\", hang_up=True, lost=True)",
     "self.hold_patch(\"peer lost\", lost=True)"),
    (PY, "game redial not resumed", "        if self.links and self.links.patch and self.links.patch.active:\n            call.update(",
     "        if False:\n            call.update("),
    (PY, "redial HELLO not checked", "\"last_rx\": now - REATTACH_QUIET_S if mode == \"relay\" else now", "\"last_rx\": now"),
    (PY, "dropped call ends the relay", "            self.links.hold_patch(\"local call ended\")\n            return", "            pass"),
    (PY, "peer not told of a drop", "            pt.lost_drop = lost\n            self._send_hangup(pt)", "            pt.lost_drop = lost"),
    (PY, "peer's drop not mirrored", "        self.hold_patch(\"its call dropped\", tell=False, hang_up=True)", "        pass"),
    (PY, "drop notice not deduplicated", "pt.hid != p.hid or n <= pt.peer_drops:", "pt.hid != p.hid:"),
    (PY, "same-silence drop mirrored", "        if lost and pt.lost_drop:", "        if False:"),
    (PY, "lost notice not repeated", "            self._send_hangup(pt)       # it may", "            pass       # it may"),
    (PY, "held relay never times out", "if pt and pt.held_since is not None and now - pt.held_since > HELD_S:", "if False:"),
    (PY, "held relay outlives the peer leaving", "            elif pt.peer_joined and pt.held_since is not None:", "            elif False:"),
    (PY, "redial loses patch_was", "call.update(resumed=True, relay_game=self.links.resume_patch())",
     "call.update(resumed=True, relay_game=0 * self.links.resume_patch())"),
    (PY, "WELCOME without patch_was", "nb + struct.pack(\">I\", was)", "nb + struct.pack(\">I\", 0)"),
    (PY, "identity not persisted", "            hid = bytes.fromhex(d[\"id\"])", "            hid = os.urandom(8)"),
    (PY, "recent peer HELLO refused", "        elif self._is_recent(hid):\n            out.append(", "        elif False:\n            out.append("),
    (PY, "no relink HELLOs", "            self._hello(p.addr if p is not None else r[\"addr\"], h.n, key=h.key)", "            pass"),
    (PY, "linked-only peer introduced", "if q is not n and q.played and q.state", "if q is not n and q.state"),
    (PY, "newcomer never introduced", "                p.found = p.intro_due = True", "                p.found = True"),
    (PY, "introduction from any peer accepted", "        if not (p.members is not None or p.played or (p.found and now - "
     "p.since < INTRO_WINDOW_S)):", "        if False:"),
    (PY, "introduction window unbounded", "(p.found and now - p.since < INTRO_WINDOW_S)", "(p.found)"),
    (PY, "played on our GO alone", "        if pt.peer_joined:\n            self.mark_played", "        if True:\n            self.mark_played"),
    (PY, "played on its INFO alone", "                if pt.active:\n                    self.mark_played(p)",
     "                if True:\n                    self.mark_played(p)"),
    (PY, "played never marked", "            p.played = True\n", "            pass\n"),
    (PY, "played not persisted", "\"token\": token, \"played\": bool(v.get(\"played\"))}", "\"token\": token, \"played\": False}"),
    (PY, "token not persisted", "                token = bytes.fromhex(v.get(\"token\", \"\"))", "                token = os.urandom(TOKEN_LEN)"),
    (PY, "impostor keeps the played mark", "            if h.pub is not None:\n                p.found", "            if h.pub is not None and r is None:\n                p.found"),
    (PY, "datagram tag not checked", "        if not hmac.compare_digest(_mac(p.sess, data[:-TAG_LEN])", "        if False and (_mac(p.sess, data[:-TAG_LEN])"),
    (PY, "replayed datagrams accepted", "        if not self._fresh(p, struct.unpack(", "        if False and (p, struct.unpack("),
    (PY, "replay window ignores repeats", "if d >= REPLAY_WINDOW or (p.rx_mask >> d) & 1:", "if d >= REPLAY_WINDOW:"),
    (PY, "HELLO MAC not checked", "return key is not None and hmac.compare_digest(_mac(key, b\"hello\", hid, head)[:HELLO_MAC], mac)",
     "return key is not None"),
    (PY, "handshake nonce reused", "        self.hs[hid] = Handshake(h.key)  #", "        pass  #"),
    (PY, "echo not checked", "        if authed and echo == h.n:", "        if authed:"),
    (PY, "stopping BYE taken as a hang-up", "if body[:1] == bytes([BYE_STOPPING]):", "if False:"),
    (PY, "hung-up peer relinked", "            self._forget_recent(p.hid)\n            self.hung_up[p.hid]",
     "            pass\n            self.hung_up[p.hid]"),
    (PY, "GO replies answered", "and not body[16:17] == bytes([GO_REPLY]):", ":"),
    (PY, "committed GO never repeated", "                self._send_go(p, pt.my_go, reply=True)", "                pass"),
    (PY, "picked disc not loaded", "            self.launch_at = self.clock() + LAUNCH_DELAY_S\n            self.launch_until, "
     "self.launch_waited = self.launch_at + LAUNCH_WAIT_S, False\n            if self.links", "            pass\n"
     "            self.launch_until, self.launch_waited = 0, False\n            if self.links"),
    (PY, "partner's pick not loaded", "            self.launch_at = self.clock() + LAUNCH_DELAY_S\n            self.launch_until, "
     "self.launch_waited = self.launch_at + LAUNCH_WAIT_S, False\n            self.links.want_launch", "            pass\n"
     "            self.launch_until, self.launch_waited = 0, False\n            self.links.want_launch"),
    (PY, "load before the answer", "LAUNCH_DELAY_S = 0.5 ", "LAUNCH_DELAY_S = 0.0 "),
    (PY, "loaded without MiSTer_cmd", "launch = bool(g and self.launcher and self.launcher.available())",
     "launch = bool(g and self.launcher)"),
    (PY, "MGL names no core", "<rbf>%s</rbf>", "<rbf></rbf>"),
    (PY, "MGL path not relative to the games folder", "                return rel\n        return os.path.abspath(cue)",
     "                return cue\n        return os.path.abspath(cue)"),
    (PY, "HELLO keeps a pending load", "            self.launch_at = None\n            self._set_pick(0)",
     "            self._set_pick(0)"),
    (PY, "pick never expires", "self.pick_until = self.clock() + PICK_S if game else None", "self.pick_until = None"),
    (PY, "pick not sent to peers", "            self.links.set_local(pick=game)", "            pass"),
    (PY, "peer's pick not read", "        p.name, p.where, p.game, p.title, p.pick = name, where, game, title, pick",
     "        p.name, p.where, p.game, p.title = name, where, game, title"),
    (PY, "pick not shown in STATE", "            return W_SWITCHING, p.pick", "            pass"),
    (PY, "old Saturn told SWITCHING", "call[\"ver\"] >= PICK_SATURN_VERSION", "True"),
    (PY, "payload sizes not checked", "if match_id and at + size + sum(", "if match_id or at + size + sum("),
    (PY, "newest disc build not preferred", "st.st_mtime > found[got[0]][\"mtime\"]", "st.st_mtime < found[got[0]][\"mtime\"]"),
    (PY, "scan depth unbounded", "            if d.rstrip(os.sep).count(os.sep) - base >= self.depth:", "            if False:"),
    (PY, "GAMES page overflows a frame", "if 5 + len(out) + len(row) > MAX_LEN - 2:", "if 5 + len(out) > MAX_LEN - 2:"),
    (PY, "cache keeps vanished discs", "self.games = [g for g in json.load(f) if os.path.isfile(g[\"cue\"])]",
     "self.games = json.load(f)"),
    (PY, "MiSTer_cmd write blocks", "os.O_WRONLY | os.O_NONBLOCK |", "os.O_WRONLY |"),
    (PY, "menu logged as the switchboard", "\"in the switchboard\" if game else \"in a menu\"", "\"in the switchboard\""),
    (PY, "load sent while a core loads", "why = \"a core is still loading\" if self.launcher.loading() else None",
     "why = None"),
    (PY, "no reader not retried", "if e.errno != errno.ENXIO:", "if True:"),
    (PY, "launch retried forever", "        if now >= self.launch_until:", "        if False:"),
    (PY, "a failed core load blocks loads", "if same and self.clock() - self.sent_at < LOAD_SETTLE_S:", "if same:"),
    (PY, "lobby waits on while away", "if self.entry and not (self.in_lobby and self.present and not "
     "self._house_blocked()):", "if self.entry and not self.in_lobby:"),
    (PY, "no wait after a pairing", "                if \"wait\" not in self.mm_plan:\n"
     "                    self.mm_plan.append(\"wait\")", "                if False:\n                    pass"),
    (PY, "status polled every second", "            self.next_status = now + POLL_S\n        self.mm_issued",
     "            self.next_status = now + 1.0\n        self.mm_issued"),
    (PY, "re-wait every 20 s", "self.next_rewait = now + random.uniform(*REWAIT_S)", "self.next_rewait = now + 20.0"),
    (PY, "link cap 6", "MAX_PEERS = 20", "MAX_PEERS = 6"),
    (PY, "every household member holds the entry", "        return min(holders) == self.hid", "        return True"),
    (PY, "household not blocked by a member away", "            if not p.lflags & L_PRESENT and p.absent < "
     "HOUSE_BLOCK_S:\n                return False", "            if False:\n                return False"),
    (PY, "no mesh introductions", "if min((a.members & b.members) | {self.hid}) != self.hid:", "if True:"),
    (PY, "decline not sent", "                self._send(D_DECLINE, b\"\", p)", "                pass"),
    (PY, "accept starts a game", "        return p.hid if self.want == g else None", "        return p.hid"),
    (PY, "partner's pick not taken", "        self.want, self.want_t, self.want_pick = p.want, p.want_t, True",
     "        return"),
    (PY, "pick used again after a game", "self.want, self.want_until, self.want_launch = 0, None, False      # the "
     "pick is used up", "pass"),
    (PY, "idle never leaves", "elif self.touch_counts and now - self.last_touch >= IDLE_LEAVE_S:", "elif False:"),
    (PY, "away never leaves", "now - self.absent_since >= GONE_LEAVE_S):", "now - self.absent_since >= 10 * "
     "GONE_LEAVE_S):"),
    (PY, "OFF not shown", "if self.lobby_on and where == W_SWITCHBOARD and not self.present:", "if False:"),
    (PY, "a silent Saturn still present", "(c[\"mode\"] == \"relay\" or self.clock() - c[\"last_frame\"] < "
     "PRESENT_S)", "True"),
    (PY, "game list not asked for", "            self._send(D_GAMES_Q, bytes([p.games_gen & 0xFF]), p)",
     "            pass"),
    (PY, "other version not said", "            fl |= GAME_OTHER_VERSION", "            pass"),
    (PY, "no pending start in WELCOME", "if ver >= LOBBY_SATURN_VERSION and pend:", "if False:"),
    (PY, "any folder read", "if n.lower() == ONLINE_FOLDER and", "if True and"),
    (PY, "LAN announce ignored", "if cand is None and self._lan_ok(addr, flags, echo):", "if False:"),
    (PY, "leaving says no BYE", "                continue\n            self._bye(p)\n            self._peer_ended(p, "
     "\"we left the lobby\")", "                continue\n            self._peer_ended(p, \"we left the lobby\")"),
    (PY, "clean exit keeps the entry", "        if self.entry and self.entry_ip:", "        if False:"),
    (PY, "hung-up peer introduced again", "            if self.clock() < self.hung_up.get(hid, 0):", "            if False:"),
    (PY, "menu: client list ignored", "        if self.client_games is not None:\n            return sorted(", "        if False:\n            return sorted("),
    (PY, "menu: LOAD never sent", "            if load:\n                return encode(T_LOAD", "            if False:\n                return encode(T_LOAD"),
    (PY, "menu: partner pick not told", "            self.load = (game, LOAD_PARTNER)", "            pass"),
    (PY, "menu: own pick loads on the MiSTer", "        if self.saturn_caps & CAP_LOADS_DISCS:\n            self.launch_at = None",
     "        if False:\n            self.launch_at = None"),
    (PY, "menu: LOADING not shown", "            L.loading = True", "            L.loading = False"),
    (PY, "menu: LOAD sent to any client", "        if self.saturn_caps & CAP_LOADS_DISCS:\n            if self.client_games",
     "        if True:\n            if self.client_games"),
    (PY, "menu: failed load keeps the start", "                L.drop_want(\"our Saturn cannot load it\")", "                pass"),
    (PY, "menu: dropped pick adopted again", "        self.want_done_t = max(self.want_t, p.want_t if p else 0, self.want_done_t)", "        pass"),
    (PY, "menu: LOADING does not end LOAD", "        if self.load and self.load[0] == game:\n            self.load = None",
     "        if False:\n            self.load = None"),
    (PY, "menu: list never lapses", "now - self.away_since >= GONE_LEAVE_S:", "False:"),
    (PY, "menu: partial list used", "        if got >= total:\n            self.client_games", "        if True:\n            self.client_games"),
    (PY, "menu: cap not advertised", "| CAP_LOBBY | CAP_MENU", "| CAP_LOBBY"),
    (PY, "menu: list not sent to peers", "            links.games_source = self.games_source",
     "            links.games_source = lambda: (self.shelf.gen, self.shelf.listing(), self.shelf.plain())"),
    (PY, "menu: new list keeps its gen", "self.list_key, self.list_gen = key, (self.list_gen + 1) & 0xFF", "self.list_key = key"),
    (PY, "menu: page past total accepted", "        if start + n > total:", "        if False:"),
    (PY, "menu: LOADING never lapses", "if self.loading_until is not None and now >= self.loading_until:", "if False:"),
    (PY, "LAN announce ignores --lan-addr", "self._hello((self.lan_addr, port), self.lan_n,",
     "self._hello((\"255.255.255.255\", port), self.lan_n,"),
    (PY, "same-NAT HELLO ignores --lan-addr", "self._hello((self.lan_addr, port), c.n,",
     "self._hello((\"255.255.255.255\", port), c.n,"),
    (PY, "--lan-addr not applied", "        links.lan_addr = a.lan_addr\n", ""),
    (PY, "ls: pad in the wrong seat", "            self.relay.put(seat, first + i, int.from_bytes(",
     "            self.relay.put((seat + 1) % self.seats, first + i, int.from_bytes("),
    (PY, "ls: delta not on the last bundle", "                cur, k, w = bytearray(self.last), 2, self.width",
     "                cur, k, w = bytearray(len(self.last)), 2, self.width"),
    (PY, "ls: down check byte ignored", "                if ls_chk(self.body) != b:", "                if False:"),
    (PY, "ls: any frame taken", "                if b == self.next & 0xFF:", "                if True:"),
    (PY, "ls: up check byte ignored", "            if ls_chk(self.buf[1:n - 1]) == self.buf[n - 1]:", "            if True:"),
    (PY, "ls: no go-back", "                    self.sent = r\n", "                    pass\n"),
    (PY, "ls: go-back while in flight", "self.clock() - self.sent_at.get(r, 0.0) >= LS_NAK_S):", "True):"),
    (PY, "ls: budgets reset, not added", "self.credit = min(self.credit + self.burst, self.burst_max)", "self.credit = self.burst"),
    (PY, "ls: budget never capped", "self.credit = min(self.credit + self.burst, self.burst_max)", "self.credit += self.burst"),
    (PY, "ls: wide budget not raised", "self.burst = max(LS_BURST, 4 + seats * width)", "self.burst = LS_BURST"),
    (PY, "ls: wide pads cut to a byte", "        return b & 0xFFFF\n", "        return b & 0xFF\n"),
    (PY, "ls: wide pad bytes swapped", "cur[i * w:(i + 1) * w] = self.body[k:k + w]", "cur[i * w:(i + 1) * w] = self.body[k:k + w][::-1]"),
    (PY, "ls: wide up pad read low byte only", "int.from_bytes(self.buf[2:n - 2], \"big\")", "self.buf[n - 3]"),
    (PY, "ls: session seed per helper", "return zlib.crc32(struct.pack(\">I\", sid)) or 1", "return zlib.crc32(os.urandom(4)) or 1"),
    (PY, "a lockstep game counts as idle", "            self.last_touch = now           # a lockstep game", "            pass  # "),
    (PY, "ls: hold ignored", "        while (self.hold is None or self.next < self.hold) and not self.missing():",
     "        while not self.missing():"),
    (PY, "ls: pad width not checked at START", " or \\\n                width != self.cfg[\"pad\"]:", ":"),
    (PY, "ls: lost seat waits forever", "now - self.heard[s] >= LS_LOST_S]", "False]"),
    (PY, "ls: silent seat given up at once", "now - self.heard[s] >= LS_LOST_S]", "now - self.heard[s] >= 0]"),
    (PY, "ls: desync not counted", "        if len(set(row.values())) > 1 and not row.get(\"bad\"):", "        if False:"),
    (PY, "ls: frames below the delay wait for pads", "        if self.next < self.delay:\n            return []\n", ""),
    (PY, "ls: HELLO does not re-attach", "        if any(t == T_HELLO for t, _, _ in frames):", "        if False:"),
    (PY, "ls: lost packets not filled", "                out += [(q + self.delay, self.pad) for q in range(self.run + 1, r)]", "                pass"),
    (PY, "ls: run byte not unwrapped", "        r = (base & ~0xFF) | fr8\n", "        r = fr8\n"),
    (PY, "ls: START not given", "                start = self.links.ls.pending", "                pass"),
    (PY, "ls: a seat leaving holds the host", "                    self.relay.dead.add(seat)\n                    log.info(", "                    pass\n                    log.info("),
    (PY, "ls: nothing before the first packet", "        while self.sent < self.have and self.sent <= self.run + LS_QUEUE - 1:", "        while self.sent < self.have:"),
    (C, "C crc poly", "^ 0x1021", "^ 0x1020"),
    (C, "C 2B not stuffed", "b == SB_SYNC || b == SB_ESC || b == SB_PLUS", "b == SB_SYNC || b == SB_ESC"),
    (C, "C CRC not checked", "if (sb_crc16(d->buf, len) != c) { d->bad++; return false; }", ""),
    (C, "C bad escape accepted", "if (!stuffed(b)) { cut(d); return false; }", ""),
    (C, "C LEN not range-checked", "if (d->n == 1 && (b < 2 || b > SB_MAX_LEN)) { cut(d); return false; }", ""),
    (SBC, "sbc HELLO caps fixed", "(uint8_t)(caps >> 8);", "(uint8_t)(SB_CAPS >> 8);"),
    (SBC, "sbc LOAD not reported", "if (r || s_type != SB_T_LOAD) return r;", "return r;"),
    (SBC, "sbc LOAD partner misread", "int at = 5 + get_str(", "int at = 6 + get_str("),
    (SBC, "sbc stale LOAD", "    s_type = 0;\n    int r = sbc_poll", "    int r = sbc_poll"),
    (SBC, "sbc pick 3 dropped", "r[1] <= 3 ? r[1] : 0", "r[1] <= 2 ? r[1] : 0"),
    (SBC, "sbc MY_GAMES first page only", "    } while (start < total);", "    } while (0);"),
    (SBC, "sbc LOADING status dropped", "failed ? 1 : 0 };", "0 };"),
    (PY, "lobby return: a partner leaving is no game over",
     '                self.on_game_over(pt.game, "%s left the game" % p.label())', "                pass"),
    (PY, "lobby return: a relay ending is no game over", "            self.on_game_over(pt.game, why)\n        return pt.game",
     "            pass\n        return pt.game"),
    (PY, "lobby return: the lobby disc is not found", "if lob and lobby is None:", "if False:"),
    (PY, "lobby return: for any game", "game and game == self.game and self.shelf.lobby", "game and self.shelf.lobby"),
    (PY, "lobby return: while away", "(self.in_hello or self.away_since is None)", "True"),
    (PY, "lobby return: off is ignored", "if not (self.lobby_return and game", "if not (True and game"),
    (PY, "lobby return: the same disc coming back cancels it", "if returning and not self.launch_lobby:", "if False:"),
    (SBC, "sbc START session seed dropped", "start->seed2 = got >= 26 ? get32(r + 22) : 0;", "start->seed2 = 0;"),
]


def main():
    caught = 0
    tmp = tempfile.mkdtemp()
    try:
        only = os.environ.get("PROVE_ONLY")          # e.g. PROVE_ONLY="peer cap" to rerun a few
        for path, what, old, new in MUTATIONS:
            if only and not any(o in what for o in only.split(",")):
                continue
            src = open(path).read()
            if src.count(old) != 1:
                print("STALE  %s: pattern found %d times" % (what, src.count(old)))
                continue
            dst = os.path.join(tmp, os.path.basename(path))
            with open(dst, "w") as f:
                f.write(src.replace(old, new))
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
            env[{PY: "SBHELPER_UNDER_TEST", C: "SBFRAME_UNDER_TEST", SBC: "SBC_UNDER_TEST"}[path]] = dst
            mods = {PY: ["test_sbhelper", "test_lobby", "test_games", "test_links", "test_e2e", "test_lockstep"],
                    C: ["test_sbhelper"], SBC: ["test_lobby.MenuClientC"]}[path]
            if what.startswith("ls:"):
                mods = ["test_lockstep"]
            elif "idle" in what:
                mods = ["test_lobby"]
            elif what.startswith("lobby return"):
                mods = ["test_games", "test_e2e.Play.test_a_game_over_takes_both_misters_back_to_the_lobby_disc"]
            r = subprocess.run([sys.executable, "-m", "unittest", "-f"] + mods, cwd=HERE, env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
            ok = r.returncode != 0
            caught += ok
            print("%s  %s" % ("caught" if ok else "MISSED", what))
    finally:
        shutil.rmtree(tmp)
    total = sum(1 for m in MUTATIONS if not only or any(o in m[1] for o in only.split(",")))
    print("%d of %d mutations caught" % (caught, total))
    return 0 if caught == total else 1


if __name__ == "__main__":
    sys.exit(main())
