"""Grabador/reproductor de macros para Windows.
Requiere: pip install pynput
La reproducción usa SendInput (Win32), no PyAutoGUI.
"""

import ctypes
import json
import math
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from datetime import datetime
from pathlib import Path
from queue import Queue, Empty

from pynput import keyboard, mouse


# ---------- Windows SendInput ----------

user32 = ctypes.WinDLL("user32", use_last_error=True)
ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong


def enable_dpi_awareness():
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except (AttributeError, OSError):
        pass

    try:
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
        return
    except (AttributeError, OSError):
        pass

    try:
        user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass


enable_dpi_awareness()

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ULONG_PTR)
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ULONG_PTR)
    ]


class INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT)
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [
        ("type", ctypes.c_ulong),
        ("u", INPUT_UNION)
    ]


def send(inp):
    item = INPUT()
    item.type = inp[0]

    if inp[0] == INPUT_MOUSE:
        item.mi = inp[1]
    else:
        item.ki = inp[1]

    if user32.SendInput(1, ctypes.byref(item), ctypes.sizeof(INPUT)) != 1:
        raise ctypes.WinError(ctypes.get_last_error())


# ---------- Teclas ----------

VK = {
    "Key.backspace": 0x08,
    "Key.tab": 0x09,
    "Key.enter": 0x0D,
    "Key.shift": 0x10,
    "Key.shift_l": 0x10,
    "Key.shift_r": 0x10,
    "Key.ctrl": 0x11,
    "Key.ctrl_l": 0x11,
    "Key.ctrl_r": 0x11,
    "Key.alt": 0x12,
    "Key.alt_l": 0x12,
    "Key.alt_r": 0x12,
    "Key.alt_gr": 0xA5,
    "Key.pause": 0x13,
    "Key.caps_lock": 0x14,
    "Key.esc": 0x1B,
    "Key.space": 0x20,
    "Key.page_up": 0x21,
    "Key.page_down": 0x22,
    "Key.end": 0x23,
    "Key.home": 0x24,
    "Key.left": 0x25,
    "Key.up": 0x26,
    "Key.right": 0x27,
    "Key.down": 0x28,
    "Key.insert": 0x2D,
    "Key.delete": 0x2E,
    "Key.cmd": 0x5B,
    "Key.cmd_r": 0x5C,
    "Key.print_screen": 0x2C,
    "Key.num_lock": 0x90,
    "Key.scroll_lock": 0x91,
}

for n in range(1, 13):
    VK[f"Key.f{n}"] = 0x6F + n


def key_vk(name):
    if name.startswith("vk:"):
        return int(name[3:]), False

    if name in VK:
        return VK[name], False

    if len(name) == 1:
        value = user32.VkKeyScanW(ord(name))

        if value == -1:
            raise ValueError(f"Tecla no compatible: {name!r}")

        return value & 0xFF, bool((value >> 8) & 1)

    raise ValueError(f"Tecla no reconocida: {name}")


def key_event(name, down):
    vk, needs_shift = key_vk(name)

    if needs_shift and down:
        send((INPUT_KEYBOARD, KEYBDINPUT(0x10, 0, 0, 0, 0)))

    flags = 0 if down else KEYEVENTF_KEYUP
    send((INPUT_KEYBOARD, KEYBDINPUT(vk, 0, flags, 0, 0)))

    if needs_shift and not down:
        send((INPUT_KEYBOARD, KEYBDINPUT(0x10, 0, KEYEVENTF_KEYUP, 0, 0)))


def mouse_event(flags, x=0, y=0, data=0):
    send((INPUT_MOUSE, MOUSEINPUT(x, y, data, flags, 0, 0)))


# ---------- Coordenadas de pantalla ----------

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79


def screen_point(x, y):
    left = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    top = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    width = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
    height = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)

    if width <= 1 or height <= 1:
        raise RuntimeError("No se pudieron obtener las dimensiones de pantalla.")

    nx = round((x - left) * 65535 / (width - 1))
    ny = round((y - top) * 65535 / (height - 1))

    return max(0, min(65535, nx)), max(0, min(65535, ny))


def move_to_recorded_position(x, y):
    nx, ny = screen_point(x, y)

    mouse_event(
        MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
        nx,
        ny
    )


# =========================================================
# GRABADOR Y REPRODUCTOR
# =========================================================

class MacroRecorder:

    def __init__(self, status, on_finish=None):
        self.status = status
        self.on_finish = on_finish
        self.events = []
        self.recording = False
        self.playing = False
        self.stop = threading.Event()
        self.started = 0
        self.mouse_listener = None
        self.key_listener = None
        self.last_move = None
        self.held_keys = set()
        self.held_buttons = set()
        # Evita que la parada y la reproducción toquen las teclas a la vez.
        self.lock = threading.Lock()
        self.failsafe_listener = keyboard.GlobalHotKeys(
            {"<ctrl>+<alt>+<esc>": self.on_failsafe_hotkey}
        )
        self.failsafe_listener.start()

    def add(self, event):
        if self.recording:
            event["time"] = (time.perf_counter_ns() - self.started) / 1e9
            self.events.append(event)

    def start_recording(self):
        if self.recording or self.playing:
            return

        self.events = []
        self.started = time.perf_counter_ns()
        self.last_move = None
        self.recording = True

        self.mouse_listener = mouse.Listener(
            on_move=self.on_move,
            on_click=self.on_click,
            on_scroll=self.on_scroll
        )

        self.key_listener = keyboard.Listener(
            on_press=lambda k: self.on_key(k, True),
            on_release=lambda k: self.on_key(k, False)
        )

        self.mouse_listener.start()
        self.key_listener.start()

        self.status("Grabando...")

    def on_move(self, x, y):
        point = (int(x), int(y))

        if point != self.last_move:
            self.last_move = point
            self.add({
                "type": "move",
                "x": point[0],
                "y": point[1]
            })

    def on_click(self, x, y, button, pressed):
        self.add({
            "type": "click",
            "x": int(x),
            "y": int(y),
            "button": str(button).split(".")[-1],
            "pressed": pressed
        })

    def on_scroll(self, x, y, dx, dy):
        self.add({
            "type": "scroll",
            "x": int(x),
            "y": int(y),
            "dx": int(dx),
            "dy": int(dy)
        })

    def on_key(self, key, down):
        # F1 y F2 controlan la grabación: no se guardan en la macro.
        if key == keyboard.Key.f1:
            return

        if key == keyboard.Key.f2:
            if down:
                self.stop_recording()
            return

        if isinstance(key, keyboard.KeyCode) and key.vk is not None:
            name = f"vk:{key.vk}"
        else:
            name = str(key)

        self.add({
            "type": "key_down" if down else "key_up",
            "key": name
        })

    def stop_recording(self):
        if not self.recording:
            return

        self.recording = False

        for listener in (self.mouse_listener, self.key_listener):
            if listener:
                listener.stop()

        if self.events:
            name = f"macro_{datetime.now():%Y%m%d_%H%M%S}.json"

            Path(name).write_text(
                json.dumps(self.events, indent=2, ensure_ascii=False),
                encoding="utf-8"
            )

            self.status(f"Guardada: {name} ({len(self.events)} eventos)")
        else:
            self.status("No se registraron eventos")

    def play(self, filename, repetitions=1, speed=1.0):
        """Inicia la reproducción. repetitions=0 significa bucle infinito."""
        if self.recording or self.playing:
            return False

        try:
            events = json.loads(
                Path(filename).read_text(encoding="utf-8")
            )
        except Exception as exc:
            messagebox.showerror("Error", str(exc))
            return False

        if not events:
            self.status("Macro vacía")
            return False

        if not math.isfinite(speed) or speed <= 0:
            self.status("La velocidad debe ser un número positivo")
            return False

        self.stop.clear()
        self.playing = True

        if repetitions == 0:
            self.status("Reproduciendo en bucle infinito...")
        else:
            self.status(f"Reproduciendo... (0/{repetitions})")

        threading.Thread(
            target=self.play_worker,
            args=(events, repetitions, speed),
            daemon=True
        ).start()

        return True

    def play_worker(self, events, repetitions, speed):
        error = None

        try:
            iteration = 0

            while not self.stop.is_set() and (
                repetitions == 0 or iteration < repetitions
            ):
                start = time.perf_counter()

                for e in events:
                    if self.stop.is_set():
                        break

                    target = start + float(e.get("time", 0)) / speed

                    while not self.stop.is_set():
                        remaining = target - time.perf_counter()

                        if remaining <= 0:
                            break

                        if remaining > 0.003:
                            self.stop.wait(remaining - 0.001)

                    with self.lock:
                        if self.stop.is_set():
                            break

                        self.execute(e, self.held_keys, self.held_buttons)

                if self.stop.is_set():
                    break

                iteration += 1

                if repetitions != 0:
                    self.status(
                        f"Reproduciendo... ({iteration}/{repetitions})"
                    )

        except Exception as exc:
            error = exc

        finally:
            self.release_all()
            self.playing = False

            if error:
                self.status(f"Error: {error}")
            elif self.stop.is_set():
                self.status("Reproducción detenida")
            else:
                self.status("Reproducción terminada")

            if self.on_finish:
                self.on_finish()

    def release_all(self):
        """Suelta las teclas y botones que hayan quedado presionados."""
        with self.lock:
            for key in self.held_keys:
                try:
                    key_event(key, False)
                except Exception:
                    pass

            for _, up_flag in self.held_buttons:
                try:
                    mouse_event(up_flag)
                except Exception:
                    pass

            self.held_keys.clear()
            self.held_buttons.clear()

    def execute(self, e, held_keys, held_buttons):
        kind = e.get("type")

        if kind == "move":
            move_to_recorded_position(int(e["x"]), int(e["y"]))

        elif kind == "click":
            button = e.get("button", "left")

            flags = {
                "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
                "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
                "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP)
            }

            if button in flags:
                down, up = flags[button]

                move_to_recorded_position(
                    int(e["x"]),
                    int(e["y"])
                )

                mouse_event(down if e.get("pressed") else up)

                token = (button, up)

                if e.get("pressed"):
                    held_buttons.add(token)
                else:
                    held_buttons.discard(token)

        elif kind == "scroll":
            move_to_recorded_position(
                int(e["x"]),
                int(e["y"])
            )

            if e.get("dy"):
                mouse_event(
                    MOUSEEVENTF_WHEEL,
                    data=int(e["dy"] * 120)
                )

            if e.get("dx"):
                mouse_event(
                    MOUSEEVENTF_HWHEEL,
                    data=int(e["dx"] * 120)
                )

        elif kind in ("key_down", "key_up", "key_press", "key_release"):
            down = kind in ("key_down", "key_press")
            key = e["key"]

            key_event(key, down)

            if down:
                held_keys.add(key)
            else:
                held_keys.discard(key)

    def on_failsafe_hotkey(self):
        if self.playing:
            self.emergency_stop()

    def emergency_stop(self):
        self.stop.set()
        self.release_all()

        if self.recording:
            self.recording = False

            for listener in (self.mouse_listener, self.key_listener):
                if listener:
                    listener.stop()

        self.status("Deteniendo...")


# =========================================================
# EDITOR DE MACROS
# =========================================================

class MacroEditor(tk.Toplevel):

    def __init__(self, parent, filename=None):
        super().__init__(parent)

        self.title("Editor de macros")
        self.geometry("900x560")
        self.minsize(750, 450)

        self.events = []
        self.path = None

        self.selected = set()
        self.undo_stack = []

        self.filter_var = tk.StringVar(value="Todos")

        self.create_interface()

        if filename:
            self.open_file(filename)

    # ---------- INTERFAZ ----------

    def create_interface(self):

        top = ttk.Frame(self, padding=10)
        top.pack(fill="x")

        ttk.Button(
            top,
            text="Abrir JSON",
            command=self.open_file
        ).pack(side="left", padx=3)

        ttk.Button(
            top,
            text="Guardar",
            command=self.save_file
        ).pack(side="left", padx=3)

        ttk.Button(
            top,
            text="Guardar como",
            command=self.save_as
        ).pack(side="left", padx=3)

        ttk.Label(
            top,
            text="Filtro:"
        ).pack(side="left", padx=(20, 5))

        filter_box = ttk.Combobox(
            top,
            textvariable=self.filter_var,
            values=["Todos", "Movimientos", "Clics", "Teclas"],
            state="readonly",
            width=15
        )

        filter_box.pack(side="left")

        filter_box.bind(
            "<<ComboboxSelected>>",
            lambda event: self.refresh()
        )

        table_frame = ttk.Frame(
            self,
            padding=(10, 0, 10, 5)
        )

        table_frame.pack(fill="both", expand=True)

        columns = (
            "check",
            "index",
            "time",
            "type",
            "x",
            "y",
            "detail"
        )

        self.tree = ttk.Treeview(
            table_frame,
            columns=columns,
            show="headings",
            selectmode="browse"
        )

        headings = {
            "check": "✓",
            "index": "#",
            "time": "Tiempo",
            "type": "Tipo",
            "x": "X",
            "y": "Y",
            "detail": "Detalle"
        }

        widths = {
            "check": 40,
            "index": 50,
            "time": 100,
            "type": 120,
            "x": 75,
            "y": 75,
            "detail": 250
        }

        for column in columns:
            self.tree.heading(
                column,
                text=headings[column]
            )

            self.tree.column(
                column,
                width=widths[column],
                anchor="center"
            )

        scrollbar = ttk.Scrollbar(
            table_frame,
            orient="vertical",
            command=self.tree.yview
        )

        self.tree.configure(
            yscrollcommand=scrollbar.set
        )

        self.tree.pack(
            side="left",
            fill="both",
            expand=True
        )

        scrollbar.pack(
            side="right",
            fill="y"
        )

        self.tree.bind(
            "<Button-1>",
            self.on_tree_click
        )

        self.tree.bind(
            "<Double-1>",
            self.on_double_click
        )

        bottom = ttk.Frame(self, padding=10)
        bottom.pack(fill="x")

        self.select_button = ttk.Button(
            bottom,
            text="Seleccionar todos",
            command=self.toggle_select_all
        )

        self.select_button.pack(side="left", padx=3)

        ttk.Button(
            bottom,
            text="Agregar evento",
            command=self.add_event
        ).pack(side="left", padx=3)

        ttk.Button(
            bottom,
            text="Eliminar",
            command=self.delete_events
        ).pack(side="left", padx=3)

        ttk.Button(
            bottom,
            text="Deshacer",
            command=self.undo_delete
        ).pack(side="left", padx=3)

        self.status = ttk.Label(
            bottom,
            text="Sin archivo abierto"
        )

        self.status.pack(side="right", padx=5)

    # ---------- ARCHIVOS JSON ----------

    def open_file(self, path=None):

        if not path:
            path = filedialog.askopenfilename(
                title="Abrir macro",
                filetypes=[
                    ("Archivos JSON", "*.json"),
                    ("Todos los archivos", "*.*")
                ]
            )

        if not path:
            return

        try:
            with open(path, "r", encoding="utf-8") as file:
                data = json.load(file)

            if not isinstance(data, list):
                raise ValueError(
                    "El JSON debe contener una lista de eventos."
                )

            if not all(isinstance(event, dict) for event in data):
                raise ValueError(
                    "Todos los eventos deben ser objetos JSON."
                )

            for event in data:
                timestamp = float(event.get("time", 0))

                if not math.isfinite(timestamp) or timestamp < 0:
                    raise ValueError("Se encontró un tiempo no válido.")

            self.events = data
            self.sort_events()
            self.path = path

            self.selected.clear()
            self.undo_stack.clear()

            self.refresh()

        except Exception as error:
            messagebox.showerror(
                "Error",
                f"No se pudo abrir el archivo:\n{error}"
            )

    def save_file(self):
        if not self.path:
            self.save_as()
            return

        self.write_json(self.path)

    def save_as(self):

        path = filedialog.asksaveasfilename(
            title="Guardar macro",
            defaultextension=".json",
            filetypes=[
                ("Archivos JSON", "*.json")
            ]
        )

        if not path:
            return

        self.path = path
        self.write_json(path)

    def write_json(self, path):

        try:
            with open(path, "w", encoding="utf-8") as file:
                json.dump(
                    self.events,
                    file,
                    indent=2,
                    ensure_ascii=False
                )

            self.status.config(
                text=f"Guardado: {Path(path).name}"
            )

        except Exception as error:
            messagebox.showerror(
                "Error",
                f"No se pudo guardar:\n{error}"
            )

    # ---------- ORDEN TEMPORAL ----------

    def sort_events(self):
        self.events.sort(key=lambda event: float(event.get("time", 0)))

    # ---------- TABLA Y FILTROS ----------

    def get_visible_indices(self):

        filter_type = self.filter_var.get()
        result = []

        for index, event in enumerate(self.events):
            event_type = event.get("type", "")

            if filter_type == "Todos":
                result.append(index)

            elif filter_type == "Movimientos":
                if event_type == "move":
                    result.append(index)

            elif filter_type == "Clics":
                if event_type in ("click", "scroll"):
                    result.append(index)

            elif filter_type == "Teclas":
                if event_type in ("key_down", "key_up"):
                    result.append(index)

        return result

    def get_event_detail(self, event):

        event_type = event.get("type", "")

        if event_type == "click":
            return (
                f"{event.get('button', '')} "
                f"{'presionado' if event.get('pressed') else 'liberado'}"
            )

        if event_type in ("key_down", "key_up"):
            return event.get("key", "")

        if event_type == "scroll":
            return (
                f"dx={event.get('dx', 0)}, "
                f"dy={event.get('dy', 0)}"
            )

        return ""

    def refresh(self):

        self.tree.delete(*self.tree.get_children())

        visible = self.get_visible_indices()

        self.selected = {
            index for index in self.selected
            if 0 <= index < len(self.events)
        }

        for index in visible:
            event = self.events[index]

            check = "☑" if index in self.selected else "☐"

            self.tree.insert(
                "",
                "end",
                iid=str(index),
                values=(
                    check,
                    index,
                    event.get("time", ""),
                    event.get("type", ""),
                    event.get("x", ""),
                    event.get("y", ""),
                    self.get_event_detail(event)
                )
            )

        self.update_select_button()

        self.status.config(
            text=f"{len(self.events)} eventos"
        )

    # ---------- SELECCIÓN ----------

    def on_tree_click(self, event):

        region = self.tree.identify_region(event.x, event.y)
        column = self.tree.identify_column(event.x)
        item = self.tree.identify_row(event.y)

        if not item:
            return

        if region == "cell" and column == "#1":
            index = int(item)

            if index in self.selected:
                self.selected.remove(index)
            else:
                self.selected.add(index)

            self.refresh()
            return "break"

    def toggle_select_all(self):

        visible = self.get_visible_indices()

        if not visible:
            return

        all_selected = all(
            index in self.selected
            for index in visible
        )

        if all_selected:
            for index in visible:
                self.selected.discard(index)
        else:
            self.selected.update(visible)

        self.refresh()

    def update_select_button(self):

        visible = self.get_visible_indices()

        all_selected = (
            bool(visible)
            and all(index in self.selected for index in visible)
        )

        self.select_button.config(
            text=(
                "Deseleccionar todos"
                if all_selected
                else "Seleccionar todos"
            )
        )

    # ---------- AGREGAR EVENTOS ----------

    def add_event(self):

        dialog = tk.Toplevel(self)
        dialog.title("Agregar evento")
        dialog.resizable(False, False)
        dialog.transient(self)
        dialog.grab_set()

        event_type = tk.StringVar(value="move")
        event_time = tk.StringVar(value="0")
        x_var = tk.StringVar(value="0")
        y_var = tk.StringVar(value="0")
        button_var = tk.StringVar(value="left")
        key_var = tk.StringVar(value="")
        pressed_var = tk.StringVar(value="true")
        dx_var = tk.StringVar(value="0")
        dy_var = tk.StringVar(value="0")

        fields = [
            ("Tipo", event_type),
            ("Tiempo (segundos)", event_time),
            ("Coordenada X", x_var),
            ("Coordenada Y", y_var),
            ("Botón (left/right/middle)", button_var),
            ("Tecla", key_var),
            ("Presionado (true/false)", pressed_var),
            ("Scroll dx", dx_var),
            ("Scroll dy", dy_var),
        ]

        for row, (label, variable) in enumerate(fields):

            ttk.Label(
                dialog,
                text=label
            ).grid(row=row, column=0, padx=10, pady=5, sticky="w")

            if label == "Tipo":
                widget = ttk.Combobox(
                    dialog,
                    textvariable=variable,
                    values=["move", "click", "scroll", "key_down", "key_up"],
                    state="readonly",
                    width=22
                )
            else:
                widget = ttk.Entry(
                    dialog,
                    textvariable=variable,
                    width=25
                )

            widget.grid(row=row, column=1, padx=10, pady=5)

        def save_event():

            try:
                kind = event_type.get()
                timestamp = float(event_time.get())

                if not math.isfinite(timestamp) or timestamp < 0:
                    raise ValueError("El tiempo debe ser un número positivo.")

                if kind in ("move", "click", "scroll"):
                    x = int(x_var.get())
                    y = int(y_var.get())

                if kind == "move":
                    new_event = {
                        "type": "move",
                        "time": timestamp,
                        "x": x,
                        "y": y
                    }

                elif kind == "click":
                    button = button_var.get().lower()

                    if button not in ("left", "right", "middle"):
                        raise ValueError("Botón no válido.")

                    pressed = pressed_var.get().lower()

                    if pressed not in ("true", "false"):
                        raise ValueError("Presionado debe ser true o false.")

                    new_event = {
                        "type": "click",
                        "time": timestamp,
                        "x": x,
                        "y": y,
                        "button": button,
                        "pressed": pressed == "true"
                    }

                elif kind == "scroll":
                    new_event = {
                        "type": "scroll",
                        "time": timestamp,
                        "x": x,
                        "y": y,
                        "dx": int(dx_var.get()),
                        "dy": int(dy_var.get())
                    }

                else:
                    key = key_var.get().strip()

                    if not key:
                        raise ValueError("Debes introducir una tecla.")

                    new_event = {
                        "type": kind,
                        "time": timestamp,
                        "key": key
                    }

                # Insertar respetando el orden temporal.
                index = next(
                    (
                        i for i, event in enumerate(self.events)
                        if float(event.get("time", 0)) > timestamp
                    ),
                    len(self.events)
                )

                self.events.insert(index, new_event)

                self.selected.clear()
                self.refresh()
                dialog.destroy()

            except ValueError as error:
                messagebox.showerror(
                    "Datos incorrectos",
                    str(error),
                    parent=dialog
                )

        ttk.Button(
            dialog,
            text="Agregar",
            command=save_event
        ).grid(
            row=len(fields),
            column=0,
            columnspan=2,
            pady=15
        )

    # ---------- ELIMINAR Y DESHACER ----------

    def delete_events(self):

        if self.selected:
            indices = sorted(self.selected)

        else:
            current = self.tree.selection()

            if not current:
                messagebox.showinfo(
                    "Eliminar",
                    "Selecciona un evento o marca varias casillas."
                )
                return

            indices = [int(current[0])]

        indices = [
            index for index in indices
            if 0 <= index < len(self.events)
        ]

        if not indices:
            return

        deleted = [
            (index, self.events[index].copy())
            for index in indices
        ]

        self.undo_stack.append(deleted)

        for index in reversed(indices):
            del self.events[index]

        self.selected.clear()
        self.refresh()

    def undo_delete(self):

        if not self.undo_stack:
            return

        deleted = self.undo_stack.pop()

        for index, event in sorted(
            deleted,
            key=lambda item: item[0]
        ):
            self.events.insert(index, event)

        self.sort_events()
        self.selected.clear()
        self.refresh()

    # ---------- EDICIÓN DE EVENTOS ----------

    def on_double_click(self, event):

        item = self.tree.identify_row(event.y)

        if not item:
            return

        self.edit_event(int(item))

    def edit_event(self, index):

        if not 0 <= index < len(self.events):
            return

        event = self.events[index]

        dialog = tk.Toplevel(self)
        dialog.title("Editar evento")
        dialog.geometry("390x430")
        dialog.resizable(False, False)
        dialog.transient(self)
        dialog.grab_set()

        fields = {}

        def add_field(label, key, row):

            ttk.Label(
                dialog,
                text=label
            ).grid(
                row=row,
                column=0,
                padx=10,
                pady=5,
                sticky="w"
            )

            variable = tk.StringVar(
                value=str(event.get(key, ""))
            )

            entry = ttk.Entry(
                dialog,
                textvariable=variable,
                width=28
            )

            entry.grid(
                row=row,
                column=1,
                padx=10,
                pady=5
            )

            fields[key] = variable

        add_field("Tipo", "type", 0)
        add_field("Tiempo", "time", 1)

        if "x" in event:
            add_field("X", "x", 2)

        if "y" in event:
            add_field("Y", "y", 3)

        if "button" in event:
            add_field("Botón", "button", 4)

        if "key" in event:
            add_field("Tecla", "key", 5)

        if "pressed" in event:
            add_field("Presionado", "pressed", 6)

        # ---------- CAPTURA DE COORDENADAS ----------

        capture_listener = None
        capture_active = True
        capture_queue = Queue()

        if "x" in event and "y" in event:

            ttk.Separator(
                dialog,
                orient="horizontal"
            ).grid(
                row=7,
                column=0,
                columnspan=2,
                sticky="ew",
                padx=10,
                pady=10
            )

            ttk.Label(
                dialog,
                text="Posición actual del cursor:"
            ).grid(
                row=8,
                column=0,
                columnspan=2
            )

            position_label = ttk.Label(
                dialog,
                text="X: 0   Y: 0"
            )

            position_label.grid(
                row=9,
                column=0,
                columnspan=2,
                pady=5
            )

            position_controller = mouse.Controller()

            def update_position():

                if not capture_active:
                    return

                try:
                    x, y = position_controller.position

                    position_label.config(
                        text=f"X: {x}   Y: {y}"
                    )

                except Exception:
                    pass

                dialog.after(50, update_position)

            def capture_click():

                nonlocal capture_listener

                if capture_listener is not None:
                    capture_listener.stop()

                capture_button.config(
                    text="Esperando clic...",
                    state="disabled"
                )

                with capture_queue.mutex:
                    capture_queue.queue.clear()

                def on_click(x, y, button, pressed):

                    if pressed:
                        capture_queue.put((
                            int(x),
                            int(y)
                        ))
                        return False

                capture_listener = mouse.Listener(
                    on_click=on_click
                )

                capture_listener.start()
                check_capture()

            def check_capture():

                if not capture_active:
                    return

                try:
                    x, y = capture_queue.get_nowait()

                    fields["x"].set(str(x))
                    fields["y"].set(str(y))

                    capture_button.config(
                        text="Capturar posición",
                        state="normal"
                    )

                except Empty:
                    dialog.after(30, check_capture)

            capture_button = ttk.Button(
                dialog,
                text="Capturar posición",
                command=capture_click
            )

            capture_button.grid(
                row=10,
                column=0,
                columnspan=2,
                pady=10
            )

            update_position()

        # ---------- CIERRE DEL DIÁLOGO ----------

        def close_dialog():

            nonlocal capture_active, capture_listener

            capture_active = False

            if capture_listener is not None:
                capture_listener.stop()
                capture_listener = None

            dialog.destroy()

        dialog.protocol(
            "WM_DELETE_WINDOW",
            close_dialog
        )

        # ---------- APLICAR CAMBIOS ----------

        def apply_changes():

            try:
                updated = dict(event)

                for key, variable in fields.items():
                    value = variable.get().strip()

                    if key in ("x", "y"):
                        value = int(value)

                    elif key == "time":
                        value = float(value)

                        if not math.isfinite(value) or value < 0:
                            raise ValueError("Tiempo no válido.")

                    elif key == "pressed":
                        value = value.lower() in (
                            "true",
                            "1",
                            "yes",
                            "si",
                            "sí"
                        )

                    updated[key] = value

                self.events[index] = updated
                self.sort_events()

                self.refresh()
                close_dialog()

            except ValueError:
                messagebox.showerror(
                    "Error",
                    "Comprueba que las coordenadas y el tiempo sean números.",
                    parent=dialog
                )

        ttk.Button(
            dialog,
            text="Aplicar",
            command=apply_changes
        ).grid(
            row=11,
            column=0,
            columnspan=2,
            pady=15
        )


# =========================================================
# VENTANA PRINCIPAL
# =========================================================

class App:

    def __init__(self, root):

        self.root = root

        root.title("Macro Recorder - Windows")
        root.minsize(450, 420)

        self.label = tk.StringVar(value="Listo")
        self.recorder = MacroRecorder(
            self.set_status,
            self.restore_window
        )

        tk.Label(
            root,
            textvariable=self.label,
            wraplength=350
        ).pack(pady=18)

        tk.Button(
            root,
            text="Iniciar grabación (F1)",
            command=self.recorder.start_recording
        ).pack(fill="x", padx=25, pady=3)

        tk.Button(
            root,
            text="Detener grabación (F2)",
            command=self.recorder.stop_recording
        ).pack(fill="x", padx=25, pady=3)

        tk.Button(
            root,
            text="Reproducir macro",
            command=self.open_macro
        ).pack(fill="x", padx=25, pady=3)

        tk.Button(
            root,
            text="Detener reproducción",
            command=self.recorder.emergency_stop
        ).pack(fill="x", padx=25, pady=3)

        tk.Button(
            root,
            text="Editor de macros",
            command=self.open_editor
        ).pack(fill="x", padx=25, pady=3)

        # Controles de repetición
        repeat_frame = tk.Frame(root)
        repeat_frame.pack(fill="x", padx=25, pady=5)

        tk.Label(repeat_frame, text="Repeticiones:").pack(side="left")

        self.repeat_var = tk.IntVar(value=1)

        self.repeat_spin = tk.Spinbox(
            repeat_frame,
            from_=1,
            to=999999,
            width=8,
            textvariable=self.repeat_var
        )
        self.repeat_spin.pack(side="left", padx=8)

        self.infinite_var = tk.BooleanVar(value=False)

        tk.Checkbutton(
            repeat_frame,
            text="Infinito",
            variable=self.infinite_var,
            command=lambda: self.repeat_spin.config(
                state="disabled" if self.infinite_var.get() else "normal"
            )
        ).pack(side="left")

        # Control de velocidad
        speed_frame = tk.Frame(root)
        speed_frame.pack(fill="x", padx=25, pady=5)

        tk.Label(speed_frame, text="Velocidad:").pack(side="left")

        self.speed_var = tk.StringVar(value="1.0")

        ttk.Combobox(
            speed_frame,
            textvariable=self.speed_var,
            values=[
                "0.5", "0.75", "1.0", "1.25",
                "1.5", "2.0", "3.0", "4.0"
            ],
            state="readonly",
            width=8
        ).pack(side="left", padx=8)

        tk.Label(speed_frame, text="x").pack(side="left")

        tk.Label(
            root,
            text="Detener reproducción: Ctrl + Alt + Esc"
        ).pack(pady=5)

        # F1 funciona aunque la ventana no tenga el foco.
        self.hotkey_listener = keyboard.GlobalHotKeys({
            "<f1>": lambda: self.root.after(
                0, self.recorder.start_recording
            )
        })
        self.hotkey_listener.start()

        root.bind(
            "<F2>",
            lambda _: self.recorder.stop_recording()
        )

        root.protocol(
            "WM_DELETE_WINDOW",
            self.close
        )

    def set_status(self, message):
        self.root.after(0, self.label.set, message)

    def open_macro(self):

        path = filedialog.askopenfilename(
            filetypes=[
                ("Macros", "macro_*.json"),
                ("JSON", "*.json")
            ]
        )

        if not path:
            return

        try:
            repetitions = 0

            if not self.infinite_var.get():
                repetitions = int(self.repeat_var.get())

                if repetitions < 1:
                    raise ValueError("Las repeticiones deben ser positivas.")

            speed = float(self.speed_var.get())

            events = json.loads(Path(path).read_text(encoding="utf-8"))

            if not isinstance(events, list) or not events:
                raise ValueError(
                    "El archivo no contiene una lista válida de eventos."
                )

        except (ValueError, OSError, tk.TclError) as exc:
            messagebox.showerror("Error", str(exc))
            return

        if self.recorder.playing or self.recorder.recording:
            return

        # Se minimiza con iconify() y NO con withdraw(): withdraw() quita el
        # icono de la barra de tareas y los demás iconos cambian de posición.
        self.root.iconify()

        def start():
            if not self.recorder.play(path, repetitions, speed):
                self.restore_window()

        self.root.after(300, start)

    def restore_window(self):
        def restore():
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()

        self.root.after(0, restore)

    def open_editor(self):
        MacroEditor(self.root)

    def close(self):
        self.hotkey_listener.stop()
        self.recorder.failsafe_listener.stop()
        self.recorder.on_finish = None
        self.recorder.emergency_stop()
        self.root.destroy()


# =========================================================
# INICIO
# =========================================================

if __name__ == "__main__":

    if __import__("os").name != "nt":
        raise SystemExit(
            "Este programa está diseñado exclusivamente para Windows."
        )

    root = tk.Tk()
    App(root)
    root.mainloop()
