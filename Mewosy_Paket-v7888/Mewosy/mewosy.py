import asyncio
import base64
import json
import os
import re
import subprocess
import sys
import threading
import tkinter as tk
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, scrolledtext
from urllib import parse, request

BASE_DIR = Path(__file__).resolve().parent
for d in ["plugins", "bedrock_mods", "worlds", "books_news", "audio_cache"]:
    (BASE_DIR / d).mkdir(exist_ok=True)

CONFIG_PATH = BASE_DIR / "config.json"

DEFAULT_CONFIG = {
    "saglayici": "gemini",
    "anahtar": "",
    "modeller": {
        "chat": "gemini-2.5-flash",
        "vision": "gemini-2.5-flash",
        "stt": "whisper-large-v3-turbo",
    },
    "ses": {
        "motor": "edge-tts",
        "edge_voice": "tr-TR-EmelNeural",
        "komut": "",
    },
    "bedrock_rss": "https://www.minecraft.net/en-us/feeds/community-content/rss",
    "kamera_index": 0,
    "otomatik_eklenti_onayi": True,
}


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        CONFIG_PATH.write_text(
            json.dumps(DEFAULT_CONFIG, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        return json.loads(json.dumps(DEFAULT_CONFIG))
    data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    merged = json.loads(json.dumps(DEFAULT_CONFIG))
    merged.update({k: v for k, v in data.items() if k not in ("modeller", "ses")})
    merged["modeller"].update(data.get("modeller", {}))
    merged["ses"].update(data.get("ses", {}))
    return merged


class VoiceEngine:
    """Doğal ses katmanı: edge-tts öncelikli, yoksa harici komut."""

    def __init__(self, cfg: dict, log_fn):
        self.cfg = cfg
        self.log = log_fn

    def speak(self, text: str):
        clean = re.sub(r"\s+", " ", text).strip()[:600]
        if not clean:
            return
        threading.Thread(target=self._worker, args=(clean,), daemon=True).start()

    def _worker(self, text: str):
        ses_cfg = self.cfg.get("ses", {})
        motor = ses_cfg.get("motor", "edge-tts")

        if motor == "sessiz":
            return

        if motor == "komut" and ses_cfg.get("komut"):
            try:
                subprocess.Popen([ses_cfg["komut"], text], shell=False)
                return
            except Exception as e:
                self.log(f"[SES] Komut hatası: {e}")

        try:
            import edge_tts

            voice = ses_cfg.get("edge_voice", "tr-TR-EmelNeural")
            out_mp3 = BASE_DIR / "audio_cache" / f"mewosy_{uuid.uuid4().hex[:8]}.mp3"

            async def _gen():
                communicate = edge_tts.Communicate(text, voice=voice)
                await communicate.save(str(out_mp3))

            asyncio.run(_gen())
            self._play_file(out_mp3)
            return
        except Exception:
            pass

        self.log(f"[SES] {text}")

    def _play_file(self, path: Path):
        if sys.platform.startswith("win"):
            ps_cmd = (
                "Add-Type -AssemblyName PresentationCore; "
                "$p = New-Object System.Windows.Media.MediaPlayer; "
                f"$p.Open([Uri]::new('{path}')); $p.Play(); Start-Sleep -Seconds 6"
            )
            subprocess.Popen(
                ["powershell", "-WindowStyle", "Hidden", "-Command", ps_cmd],
                shell=False,
            )


class GeminiClient:
    def __init__(self, cfg: dict):
        self.cfg = cfg

    def ask(self, prompt: str, system_instruction: str = "", model_override: str | None = None) -> str:
        key = (self.cfg.get("anahtar") or "").strip()
        if not key:
            raise RuntimeError("config.json içinde 'anahtar' boş. Gemini API anahtarı ekle.")

        model = model_override or self.cfg["modeller"].get("chat", "gemini-2.5-flash")
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            f"?key={parse.quote(key)}"
        )

        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.7},
        }
        if system_instruction:
            payload["system_instruction"] = {"parts": [{"text": system_instruction}]}

        req = request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with request.urlopen(req, timeout=30) as resp:
            raw = json.loads(resp.read().decode("utf-8"))

        candidates = raw.get("candidates", [])
        if not candidates:
            return "Boş yanıt döndü."
        parts = candidates[0].get("content", {}).get("parts", [])
        return "\n".join(p.get("text", "") for p in parts if "text" in p).strip()


class MewosyCore:
    def __init__(self, cfg: dict, log_fn, confirm_fn):
        self.cfg = cfg
        self.log = log_fn
        self.confirm = confirm_fn
        self.ai = GeminiClient(cfg)
        self.voice = VoiceEngine(cfg, log_fn)

    def open_app(self, target: str) -> str:
        if sys.platform.startswith("win"):
            os.startfile(target)
            return f"Program açıldı: {target}"
        return "Bu komut Windows için hazırlandı."

    def fetch_bedrock_news(self) -> str:
        url = self.cfg.get("bedrock_rss", "")
        req = request.Request(url, headers={"User-Agent": "Mewosy/1.0"})
        with request.urlopen(req, timeout=15) as resp:
            xml_data = resp.read()
        root = ET.fromstring(xml_data)
        items = []
        for item in root.findall(".//item")[:5]:
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub = (item.findtext("pubDate") or "").strip()
            items.append(f"- {title} ({pub})\n  {link}")
        out = BASE_DIR / "books_news" / f"bedrock_{datetime.now().strftime('%Y%m%d_%H%M')}.txt"
        text = "\n".join(items) if items else "RSS içeriği bulunamadı."
        out.write_text(text, encoding="utf-8")
        return f"Bedrock haberleri kaydedildi ({out.name}):\n{text}"

    def make_bedrock_mod(self, name: str, idea: str) -> str:
        safe = re.sub(r"[^a-zA-Z0-9_-]", "_", name) or "mewosy_mod"
        mod_dir = BASE_DIR / "bedrock_mods" / safe
        bp = mod_dir / "behavior_pack"
        rp = mod_dir / "resource_pack"
        (bp / "items").mkdir(parents=True, exist_ok=True)
        (rp / "textures" / "items").mkdir(parents=True, exist_ok=True)

        bp_manifest = {
            "format_version": 2,
            "header": {
                "name": f"{safe} BP",
                "description": idea,
                "uuid": str(uuid.uuid4()),
                "version": [1, 0, 0],
            },
            "modules": [{"type": "data", "uuid": str(uuid.uuid4()), "version": [1, 0, 0]}],
        }
        rp_manifest = {
            "format_version": 2,
            "header": {
                "name": f"{safe} RP",
                "description": idea,
                "uuid": str(uuid.uuid4()),
                "version": [1, 0, 0],
            },
            "modules": [{"type": "resources", "uuid": str(uuid.uuid4()), "version": [1, 0, 0]}],
        }
        (bp / "manifest.json").write_text(json.dumps(bp_manifest, indent=2), encoding="utf-8")
        (rp / "manifest.json").write_text(json.dumps(rp_manifest, indent=2), encoding="utf-8")

        try:
            design_note = self.ai.ask(
                f"Minecraft Bedrock add-on fikri: '{idea}'. Kısa JSON/bileşen, eşya/davranış ve test planı yaz.",
                system_instruction="Sen Mewosy'nin Minecraft Bedrock mod mimarısın.",
            )
        except Exception as e:
            design_note = f"AI tasarım notu alınamadı ({e}). Taslak klasör hazır."

        (mod_dir / "TASARIM.md").write_text(f"# {safe}\n\n{design_note}\n", encoding="utf-8")
        return f"Bedrock mod hazırlandı: {mod_dir}"

    def make_world_and_model_plan(self, topic: str) -> str:
        safe = re.sub(r"[^a-zA-Z0-9_-]", "_", topic) or "dunya"
        try:
            content = self.ai.ask(
                f"'{topic}' için Minecraft dünya tasarımı (biyomlar, yapılar, lore, koordinatlar) ve 3D modelleme/blok referans planı çıkar.",
                system_instruction="Sen Mewosy'nin dünya ve modelleme tasarımcısısın.",
            )
        except Exception as e:
            content = f"AI bağlantısı yok ({e}). Yerel şablon oluşturuldu."
        out = BASE_DIR / "worlds" / f"{datetime.now().strftime('%Y%m%d_%H%M')}_{safe}.md"
        out.write_text(content, encoding="utf-8")
        return f"Dünya & modelleme planı kaydedildi: {out}"

    def book_research(self, query: str) -> str:
        try:
            summary = self.ai.ask(
                f"'{query}' konusunda kitap/kaynak öner, ana fikirleri maddeler halinde anlat ve kısa okuma rehberi hazırla.",
                system_instruction="Sen kitapları araştırıp anlaşılır anlatan Mewosy'sin.",
            )
        except Exception as e:
            return f"Kitap araştırması yapılamadı: {e}"
        safe = re.sub(r"[^a-zA-Z0-9_-]", "_", query)[:32] or "kitap"
        out = BASE_DIR / "books_news" / f"kitap_{safe}.md"
        out.write_text(summary, encoding="utf-8")
        return f"Kitap özeti hazır ({out.name}):\n{summary[:900]}"

    def evolve_plugin(self, goal: str) -> str:
        code = self.ai.ask(
            f"Şu iş için tek fonksiyonlu temiz bir Python eklentisi yaz: {goal}\n"
            "Sadece `def run(context: dict) -> str:` içeren saf Python kodu döndür, markdown bloğu kullanma.",
            system_instruction="Güvenli, yan etkisiz, stdlib ağırlıklı Python eklentisi yaz.",
        )
        code = re.sub(r"^```(?:python)?\s*|\s*```$", "", code.strip())

        if self.cfg.get("otomatik_eklenti_onayi", True):
            if not self.confirm("Mewosy Yeni Kod Yazdı", f"Şu eklenti kaydedilsin mi?\n\n{code[:800]}"):
                return "Eklenti kaydı senin tarafında iptal edildi."

        name = f"auto_{datetime.now().strftime('%H%M%S')}.py"
        path = BASE_DIR / "plugins" / name
        path.write_text(code + "\n", encoding="utf-8")
        return f"Yeni eklenti yazıldı ve kaydedildi: {path}"


class MewosyApp:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.root = tk.Tk()
        self.root.title("MEWOSY // YEŞİL HUD & AJAN")
        self.root.configure(bg="#040d07")
        self.root.geometry("1120x700")

        self.phase = 0.0
        self.hand_status = "KAMERA KAPALI"
        self.cam_running = False
        self.last_gesture_ts = 0.0
        self._cam_photo = None

        self._build_ui()
        self.core = MewosyCore(cfg, self.log, self._confirm_dialog)
        self._animate_hud()
        self.log(
            "Mewosy çevrimiçi. Komutlar: ac <app>, haber, mod <ad> <fikir>, "
            "dunya <konu>, kitap <konu>, gelis <hedef>, sor <metin>"
        )

    def _build_ui(self):
        top = tk.Frame(self.root, bg="#040d07")
        top.pack(fill="x", padx=12, pady=8)

        self.canvas = tk.Canvas(
            top, width=540, height=250, bg="#040d07",
            highlightthickness=1, highlightbackground="#165b2e"
        )
        self.canvas.pack(side="left", padx=(0, 10))

        self.cam_canvas = tk.Canvas(
            top, width=530, height=250, bg="#07170d",
            highlightthickness=1, highlightbackground="#165b2e"
        )
        self.cam_canvas.pack(side="left", fill="both", expand=True)

        btns = tk.Frame(self.root, bg="#040d07")
        btns.pack(fill="x", padx=12)

        for label, cmd in [
            ("KAMERA / EL EFEKTİ", self.toggle_camera),
            ("BEDROCK HABER", lambda: self.run_cmd("haber")),
            ("MOD TASARLA", lambda: self.run_cmd("mod mewosy_core Yeni enerji eşyası")),
            ("DÜNYA PLANI", lambda: self.run_cmd("dunya Zümrüt Vadi Krallığı")),
            ("KENDİNİ GELİŞTİR", lambda: self.run_cmd("gelis Son 5 haber başlığını özetleyen araç")),
        ]:
            tk.Button(
                btns, text=label, bg="#0d351c", fg="#6effa6",
                activebackground="#186635", relief="flat", command=cmd
            ).pack(side="left", padx=4, pady=4)

        self.console = scrolledtext.ScrolledText(
            self.root, bg="#06140b", fg="#4dff94",
            insertbackground="#4dff94", font=("Consolas", 10), height=18
        )
        self.console.pack(fill="both", expand=True, padx=12, pady=6)

        bar = tk.Frame(self.root, bg="#040d07")
        bar.pack(fill="x", padx=12, pady=(0, 10))

        self.entry = tk.Entry(
            bar, bg="#0b2415", fg="#9effc4",
            insertbackground="#9effc4", font=("Consolas", 11)
        )
        self.entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.entry.bind("<Return>", lambda _e: self._on_submit())

        tk.Button(
            bar, text="GÖNDER", bg="#166333", fg="#d5ffe6",
            relief="flat", width=12, command=self._on_submit
        ).pack(side="left")

    def _confirm_dialog(self, title: str, msg: str) -> bool:
        res = {"ok": False}
        ev = threading.Event()

        def _ask():
            res["ok"] = messagebox.askyesno(title, msg, parent=self.root)
            ev.set()

        self.root.after(0, _ask)
        ev.wait()
        return res["ok"]

    def log(self, msg: str):
        ts = datetime.now().strftime("%H:%M:%S")
        self.root.after(0, lambda: (self.console.insert("end", f"[{ts}] {msg}\n"), self.console.see("end")))

    def _animate_hud(self):
        self.canvas.delete("all")
        cx, cy = 270, 125
        self.phase += 0.06
        for r, dash, w in [(105, (14, 10), 2), (82, (5, 11), 2), (55, (), 1), (28, (3, 5), 2)]:
            off = int(self.phase * 25)
            self.canvas.create_oval(cx - r, cy - r, cx + r, cy + r, outline="#1eff7a", width=w, dash=dash)
            self.canvas.create_arc(
                cx - r - 4, cy - r - 4, cx + r + 4, cy + r + 4,
                start=(off % 360), extent=45, style="arc", outline="#9dffbe", width=2
            )
        self.canvas.create_text(cx, cy - 8, text="MEWOSY", fill="#7effb2", font=("Consolas", 16, "bold"))
        self.canvas.create_text(cx, cy + 16, text=self.hand_status, fill="#38c972", font=("Consolas", 9))
        self.root.after(60, self._animate_hud)

    def toggle_camera(self):
        if self.cam_running:
            self.cam_running = False
            self.hand_status = "KAMERA KAPALI"
            self.log("Kamera kapatıldı.")
            return
        self.cam_running = True
        self.hand_status = "EL TAKİBİ AKTİF"
        threading.Thread(target=self._camera_loop, daemon=True).start()

    def _camera_loop(self):
        try:
            import cv2
            import numpy as np
        except ImportError:
            self.log("[KAMERA] opencv-python kurulu değil (`pip install opencv-python numpy`).")
            self.cam_running = False
            return

        cap = cv2.VideoCapture(int(self.cfg.get("kamera_index", 0)))
        if not cap.isOpened():
            self.log("[KAMERA] Kamera açılamadı.")
            self.cam_running = False
            return

        prev_center = None
        while self.cam_running:
            ok, frame = cap.read()
            if not ok:
                break
            frame = cv2.flip(frame, 1)
            ycrcb = cv2.cvtColor(frame, cv2.COLOR_BGR2YCrCb)
            mask = cv2.inRange(ycrcb, (0, 133, 77), (255, 173, 127))
            mask = cv2.GaussianBlur(mask, (7, 7), 0)
            contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

            hud_frame = frame.copy()
            hud_frame[:, :, 0] = (hud_frame[:, :, 0] * 0.2).astype(np.uint8)
            hud_frame[:, :, 2] = (hud_frame[:, :, 2] * 0.2).astype(np.uint8)

            if contours:
                c = max(contours, key=cv2.contourArea)
                if cv2.contourArea(c) > 4500:
                    x, y, w, h = cv2.boundingRect(c)
                    cv2.rectangle(hud_frame, (x, y), (x + w, y + h), (80, 255, 140), 2)
                    center = (x + w // 2, y + h // 2)
                    cv2.circle(hud_frame, center, 8, (180, 255, 210), -1)
                    if prev_center and abs(center[0] - prev_center[0]) > 95:
                        now = datetime.now().timestamp()
                        if now - self.last_gesture_ts > 2.5:
                            self.last_gesture_ts = now
                            self.log("[EL HAREKETİ] Yatay kaydırma algılandı -> Bedrock haber tetiklendi.")
                            self.run_cmd("haber")
                    prev_center = center

            resized = cv2.resize(hud_frame, (530, 250))
            ok_png, buf = cv2.imencode(".png", resized)
            if ok_png:
                b64 = base64.b64encode(buf).decode("ascii")
                img = tk.PhotoImage(data=b64)
                self.root.after(0, lambda im=img: self._set_cam_img(im))

        cap.release()

    def _set_cam_img(self, img):
        self._cam_photo = img
        self.cam_canvas.delete("all")
        self.cam_canvas.create_image(0, 0, anchor="nw", image=img)

    def _on_submit(self):
        cmd = self.entry.get().strip()
        self.entry.delete(0, "end")
        if cmd:
            self.run_cmd(cmd)

    def run_cmd(self, raw: str):
        self.log(f"> {raw}")
        threading.Thread(target=self._exec_cmd, args=(raw,), daemon=True).start()

    def _exec_cmd(self, raw: str):
        parts = raw.split(" ", 2)
        verb = parts[0].lower()
        try:
            if verb == "ac" and len(parts) > 1:
                res = self.core.open_app(raw.split(" ", 1)[1].strip())
            elif verb == "haber":
                res = self.core.fetch_bedrock_news()
            elif verb == "mod" and len(parts) > 1:
                rest = raw.split(" ", 1)[1].strip().split(" ", 1)
                name = rest[0]
                idea = rest[1] if len(rest) > 1 else "Yeni mekanik"
                res = self.core.make_bedrock_mod(name, idea)
            elif verb == "dunya" and len(parts) > 1:
                res = self.core.make_world_and_model_plan(raw.split(" ", 1)[1].strip())
            elif verb == "kitap" and len(parts) > 1:
                res = self.core.book_research(raw.split(" ", 1)[1].strip())
            elif verb == "gelis" and len(parts) > 1:
                res = self.core.evolve_plugin(raw.split(" ", 1)[1].strip())
            else:
                res = self.core.ai.ask(
                    raw, system_instruction="Sen Mewosy'sin; kısa, net ve yardımsever konuş."
                )
            self.log(res)
            self.core.voice.speak(res.splitlines()[0])
        except Exception as e:
            self.log(f"[HATA] {e}")


if __name__ == "__main__":
    cfg = load_config()
    app = MewosyApp(cfg)
    app.root.mainloop()
