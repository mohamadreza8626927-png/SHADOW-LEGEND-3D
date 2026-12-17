# SHADOW LEGEND 3D - Android/LAN prototype
# Python 3 + Panda3D. Local Wi-Fi multiplayer: one phone hosts a hotspot,
# the other joins that Wi-Fi and connects using the host phone's IP address.
#
# Install for desktop testing:
#   python -m pip install panda3d
# Run:
#   python main.py
#
# NOTE: This is source code, NOT an APK. Android packaging requires a separate
# Panda3D Android build environment. Test LAN play on two devices after packaging.

import json
import math
import queue
import socket
import threading
import time

from direct.showbase.ShowBase import ShowBase
from direct.gui.DirectGui import DirectButton, DirectFrame, DirectLabel, DirectEntry
from panda3d.core import (
    AmbientLight, DirectionalLight, Vec3, WindowProperties,
    TextNode, CardMaker
)

PORT = 50555
SEND_RATE = 0.05


class LanLink:
    """Small one-opponent TCP link. The game loop never blocks on networking."""
    def __init__(self):
        self.role = None
        self.sock = None
        self.server = None
        self.thread = None
        self.running = False
        self.inbox = queue.Queue()
        self.lock = threading.Lock()
        self.local_state = {"x": 0.0, "z": 0.0, "yaw": 0.0, "attack": 0}
        self.remote_state = {"x": 2.0, "z": 0.0, "yaw": 180.0, "attack": 0}
        self.status = "Offline"

    def start_host(self):
        self.stop()
        self.role = "host"
        self.running = True
        self.status = "Waiting for player..."
        self.thread = threading.Thread(target=self._host_worker, daemon=True)
        self.thread.start()

    def _host_worker(self):
        try:
            self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.server.bind(("0.0.0.0", PORT))
            self.server.listen(1)
            self.server.settimeout(1.0)
            while self.running:
                try:
                    conn, addr = self.server.accept()
                except socket.timeout:
                    continue
                self.sock = conn
                self.sock.settimeout(0.15)
                self.status = "Player connected: " + addr[0]
                self._exchange_loop(host=True)
                break
        except Exception as exc:
            self.status = "Host error: " + str(exc)
        finally:
            self.running = False

    def start_client(self, ip):
        self.stop()
        self.role = "client"
        self.running = True
        self.status = "Connecting..."
        self.thread = threading.Thread(target=self._client_worker, args=(ip,), daemon=True)
        self.thread.start()

    def _client_worker(self, ip):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(8)
            s.connect((ip.strip(), PORT))
            s.settimeout(0.15)
            self.sock = s
            self.status = "Connected to host"
            self._exchange_loop(host=False)
        except Exception as exc:
            self.status = "Connection failed: " + str(exc)
        finally:
            self.running = False

    def _exchange_loop(self, host):
        buf = b""
        last_send = 0
        while self.running:
            now = time.time()
            if now - last_send >= SEND_RATE:
                try:
                    with self.lock:
                        state = dict(self.local_state)
                    packet = (json.dumps(state) + "\n").encode("utf-8")
                    self.sock.sendall(packet)
                    last_send = now
                except Exception:
                    break
            try:
                chunk = self.sock.recv(2048)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    try:
                        data = json.loads(line.decode("utf-8"))
                        if isinstance(data, dict):
                            with self.lock:
                                self.remote_state.update(data)
                    except Exception:
                        pass
            except socket.timeout:
                pass
            except Exception:
                break
        self.status = "Disconnected"
        self.running = False

    def update_local(self, x, z, yaw, attack=0):
        with self.lock:
            self.local_state = {
                "x": float(x), "z": float(z),
                "yaw": float(yaw), "attack": int(attack)
            }

    def get_remote(self):
        with self.lock:
            return dict(self.remote_state)

    def stop(self):
        self.running = False
        for obj in (self.sock, self.server):
            try:
                if obj:
                    obj.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
            try:
                if obj:
                    obj.close()
            except Exception:
                pass
        self.sock = None
        self.server = None
        self.status = "Offline"


class ShadowLegend(ShowBase):
    def __init__(self):
        super().__init__()
        self.disableMouse()
        props = WindowProperties()
        props.setTitle("SHADOW LEGEND 3D")
        props.setSize(960, 600)
        self.win.requestProperties(props)

        self.link = LanLink()
        self.page = "menu"
        self.buttons = []
        self.player_pos = Vec3(0, 0, 0)
        self.enemy_pos = Vec3(2, 0, 0)
        self.player_yaw = 0
        self.enemy_yaw = 180
        self.health = 100
        self.enemy_health = 100
        self.score = 0
        self.attack_until = 0
        self.remote_attack_seen = 0
        self.keys = set()
        self.settings = {"quality": "Low", "sound": True, "sensitivity": 1.0}
        self.ip_entry = None
        self.status_label = None
        self.touch_move = {"forward": False, "back": False, "left": False, "right": False}
        self._setup_scene()
        self._bind_keys()
        self.show_menu()
        self.taskMgr.add(self.update, "game-update")

    def _setup_scene(self):
        self.setBackgroundColor(0.025, 0.03, 0.07, 1)
        amb = AmbientLight("ambient")
        amb.setColor((0.55, 0.55, 0.68, 1))
        self.render.setLight(self.render.attachNewNode(amb))
        sun = DirectionalLight("sun")
        sun.setColor((0.9, 0.85, 0.75, 1))
        sun_np = self.render.attachNewNode(sun)
        sun_np.setHpr(-35, -55, 0)
        self.render.setLight(sun_np)

        self.arena = self.loader.loadModel("models/misc/rgbCube")
        self.arena.reparentTo(self.render)
        self.arena.setScale(12, 12, 0.15)
        self.arena.setPos(0, 0, -0.3)
        self.arena.setColor(0.12, 0.16, 0.22, 1)

        # Decorative low-poly pillars around the arena.
        self.pillars = []
        for x, y in [(-10,-8), (-10,8), (10,-8), (10,8)]:
            p = self.loader.loadModel("models/misc/rgbCube")
            p.reparentTo(self.render)
            p.setScale(0.6, 0.6, 2.5)
            p.setPos(x, y, 2.2)
            p.setColor(0.18, 0.3, 0.48, 1)
            self.pillars.append(p)

        self.player = self._make_fighter((0.12, 0.65, 1.0, 1))
        self.opponent = self._make_fighter((1.0, 0.25, 0.22, 1))
        self.player.setPos(self.player_pos)
        self.opponent.setPos(self.enemy_pos)
        self.camera.setPos(0, -15, 11)
        self.camera.lookAt(0, 0, 1)

    def _make_fighter(self, color):
        root = self.render.attachNewNode("fighter")
        body = self.loader.loadModel("models/misc/rgbCube")
        body.reparentTo(root)
        body.setScale(0.48, 0.32, 0.85)
        body.setPos(0, 0, 0.95)
        body.setColor(*color)
        head = self.loader.loadModel("models/misc/rgbCube")
        head.reparentTo(root)
        head.setScale(0.28, 0.28, 0.28)
        head.setPos(0, 0, 1.95)
        head.setColor(0.88, 0.76, 0.62, 1)
        sword = self.loader.loadModel("models/misc/rgbCube")
        sword.reparentTo(root)
        sword.setScale(0.08, 0.65, 0.08)
        sword.setPos(0.62, 0.35, 1.05)
        sword.setColor(0.78, 0.88, 1, 1)
        root.sword = sword
        return root

    def _bind_keys(self):
        for key in ["w", "a", "s", "d", "arrow_up", "arrow_down",
                    "arrow_left", "arrow_right", "shift", "space", "escape"]:
            self.accept(key, self.keys.add, [key])
            self.accept(key + "-up", self.keys.discard, [key])
        self.accept("mouse1", self.attack)
        self.accept("enter", self.join_game)

    def clear_ui(self):
        for item in self.buttons:
            try:
                item.destroy()
            except Exception:
                pass
        self.buttons = []
        if self.ip_entry:
            self.ip_entry.destroy()
            self.ip_entry = None
        if self.status_label:
            self.status_label.destroy()
            self.status_label = None

    def label(self, text, y, scale=0.07):
        obj = DirectLabel(text=text, scale=scale, pos=(0, 0, y),
                          text_fg=(0.85, 0.92, 1, 1),
                          frameColor=(0, 0, 0, 0))
        self.buttons.append(obj)
        return obj

    def button(self, text, y, command, x=0, width=0.22):
        obj = DirectButton(text=text, scale=0.06, pos=(x, 0, y),
                           command=command, frameColor=(0.08, 0.22, 0.38, 0.95),
                           text_fg=(1, 1, 1, 1), pad=(0.45, 0.3))
        self.buttons.append(obj)
        return obj

    def show_menu(self):
        self.page = "menu"
        self.clear_ui()
        self.label("SHADOW LEGEND 3D", 0.62, 0.105)
        self.label("SWORD FIGHT  |  LOCAL WI-FI MULTIPLAYER", 0.48, 0.042)
        self.button("SINGLE PLAYER", 0.22, self.start_single)
        self.button("TWO PLAYERS - HOTSPOT / WI-FI", 0.04, self.show_lan)
        self.button("SETTINGS", -0.14, self.show_settings)
        self.button("ABOUT", -0.32, self.show_about)
        self.button("EXIT", -0.50, self.userExit)

    def show_lan(self):
        self.page = "lan"
        self.clear_ui()
        self.label("LOCAL WI-FI MULTIPLAYER", 0.62, 0.08)
        self.label("One phone: turn on Hotspot and tap HOST.", 0.43, 0.045)
        self.label("Other phone: join that Wi-Fi, enter host IP, tap JOIN.", 0.32, 0.038)
        self.button("HOST GAME", 0.12, self.host_game)
        self.ip_entry = DirectEntry(text="", scale=0.055, pos=(-0.34, 0, -0.08),
                                    initialText="192.168.43.1",
                                    numLines=1, focus=0, width=12)
        self.button("JOIN GAME", -0.25, self.join_game)
        self.status_label = DirectLabel(text=self.link.status, scale=0.04,
                                        pos=(0, 0, -0.43), frameColor=(0,0,0,0))
        self.buttons.append(self.status_label)
        self.button("BACK", -0.60, self.show_menu)

    def host_game(self):
        self.link.start_host()
        self.start_match("host")

    def join_game(self):
        if self.page != "lan" or not self.ip_entry:
            return
        ip = self.ip_entry.get()
        self.link.start_client(ip)
        self.start_match("client")

    def start_single(self):
        self.link.stop()
        self.start_match("single")

    def start_match(self, mode):
        self.page = "game"
        self.mode = mode
        self.player_pos = Vec3(-2, 0, 0)
        self.enemy_pos = Vec3(2, 0, 0)
        self.player_yaw = 0
        self.enemy_yaw = 180
        self.health = self.enemy_health = 100
        self.score = 0
        self.player.setPos(self.player_pos)
        self.opponent.setPos(self.enemy_pos)
        self.player.show()
        self.opponent.show()
        self.clear_ui()
        self.label("WASD / ARROWS: MOVE     SPACE: ATTACK     ESC: MENU", 0.91, 0.035)
        self.label("On phone: use the touch buttons on screen.", 0.82, 0.032)
        self.health_label = DirectLabel(text="", scale=0.05, pos=(-1.0,0,0.88),
                                        frameColor=(0,0,0,0), text_align=TextNode.ALeft)
        self.enemy_label = DirectLabel(text="", scale=0.05, pos=(0.45,0,0.88),
                                       frameColor=(0,0,0,0), text_align=TextNode.ALeft)
        self.buttons += [self.health_label, self.enemy_label]
        # Large touch-friendly buttons. These are also clickable with a mouse.
        self.touch_buttons = []
        for txt, key, x, z in [
            ("▲","forward",-1.15,-0.48), ("▼","back",-1.15,-0.72),
            ("◀","left",-1.38,-0.60), ("▶","right",-0.92,-0.60),
            ("ATTACK","attack",1.12,-0.58)
        ]:
            b = DirectButton(text=txt, scale=0.065, pos=(x,0,z),
                             command=self.touch_action, extraArgs=[key],
                             frameColor=(0.1,0.35,0.55,0.8), pad=(0.35,0.3))
            self.buttons.append(b)
            self.touch_buttons.append(b)

    def touch_action(self, key):
        if key == "attack":
            self.attack()
        else:
            self.touch_move[key] = True
            # Short tap movement; keyboard remains available for desktop.
            self.taskMgr.doMethodLater(0.22, self.release_touch, "release-" + key,
                                       extraArgs=[key])

    def release_touch(self, key):
        self.touch_move[key] = False
        from direct.task import Task
        return Task.done

    def attack(self):
        if self.page != "game":
            return
        now = time.time()
        if now < self.attack_until:
            return
        self.attack_until = now + 0.35
        if self.mode == "single":
            if (self.enemy_pos - self.player_pos).length() < 3.0:
                self.enemy_health = max(0, self.enemy_health - 18)
                if self.enemy_health == 0:
                    self.score += 1
                    self.enemy_health = 100
                    self.enemy_pos = Vec3(2, 0, 0)
        else:
            self.link.update_local(self.player_pos.x, self.player_pos.y,
                                   self.player_yaw, 1)

    def show_settings(self):
        self.page = "settings"
        self.clear_ui()
        self.label("SETTINGS", 0.60, 0.09)
        self.label("Graphics quality: " + self.settings["quality"], 0.30, 0.055)
        self.button("LOW", 0.12, lambda: self.set_quality("Low"), x=-0.28)
        self.button("MEDIUM", 0.12, lambda: self.set_quality("Medium"), x=0.28)
        self.label("Sound: " + ("ON" if self.settings["sound"] else "OFF"), -0.12, 0.055)
        self.button("TOGGLE SOUND", -0.30, self.toggle_sound)
        self.button("BACK", -0.55, self.show_menu)

    def set_quality(self, value):
        self.settings["quality"] = value
        self.show_settings()

    def toggle_sound(self):
        self.settings["sound"] = not self.settings["sound"]
        self.show_settings()

    def show_about(self):
        self.page = "about"
        self.clear_ui()
        self.label("ABOUT SHADOW LEGEND 3D", 0.55, 0.075)
        self.label("A low-poly sword fighting prototype.", 0.25, 0.05)
        self.label("Local multiplayer uses the same Wi-Fi / phone hotspot.", 0.08, 0.038)
        self.label("Connect both devices to the same hotspot.", -0.05, 0.038)
        self.button("BACK", -0.42, self.show_menu)

    def update(self, task):
        dt = min(globalClock.getDt(), 0.05)
        if self.page != "game":
            if self.page == "lan" and self.status_label:
                self.status_label["text"] = self.link.status
            return task.cont

        move = Vec3(0, 0, 0)
        if "w" in self.keys or "arrow_up" in self.keys or self.touch_move["forward"]:
            move.y += 1
        if "s" in self.keys or "arrow_down" in self.keys or self.touch_move["back"]:
            move.y -= 1
        if "a" in self.keys or "arrow_left" in self.keys or self.touch_move["left"]:
            move.x -= 1
        if "d" in self.keys or "arrow_right" in self.keys or self.touch_move["right"]:
            move.x += 1
        if move.length() > 0:
            move.normalize()
            self.player_pos += move * (5.0 * dt * self.settings["sensitivity"])
            self.player_yaw = math.degrees(math.atan2(move.x, move.y))
        self.player_pos.x = max(-9, min(9, self.player_pos.x))
        self.player_pos.y = max(-7, min(7, self.player_pos.y))
        self.player.setPos(self.player_pos)
        self.player.setH(self.player_yaw)

        if self.mode == "single":
            delta = self.player_pos - self.enemy_pos
            if delta.length() > 1.5:
                delta.normalize()
                self.enemy_pos += delta * (2.1 * dt)
            elif time.time() % 1.8 < dt:
                self.health = max(0, self.health - 5)
            self.opponent.setPos(self.enemy_pos)
            self.opponent.lookAt(self.player)
        else:
            self.link.update_local(self.player_pos.x, self.player_pos.y, self.player_yaw)
            remote = self.link.get_remote()
            self.enemy_pos = Vec3(remote.get("x", 2), remote.get("z", 0), 0)
            self.opponent.setPos(self.enemy_pos)
            self.opponent.setH(remote.get("yaw", 180))
            if remote.get("attack", 0):
                if (self.enemy_pos - self.player_pos).length() < 2.6:
                    self.health = max(0, self.health - 0.25)
        self.camera.setPos(self.player_pos.x, self.player_pos.y - 13, 9)
        self.camera.lookAt(self.player_pos.x, self.player_pos.y, 0.8)
        self.health_label["text"] = "YOU: " + str(int(self.health)) + " HP"
        self.enemy_label["text"] = ("ENEMY: " + str(int(self.enemy_health)) + " HP"
                                    if self.mode == "single" else "OPPONENT")
        if "escape" in self.keys:
            self.show_menu()
            self.keys.discard("escape")
        return task.cont


def task_done():
    from direct.task import Task
    return Task.done


app = ShadowLegend()
app.run()
