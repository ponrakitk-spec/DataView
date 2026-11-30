"""Local posting history, group URL validation, and status recognition."""
from __future__ import annotations

import csv
import hashlib
import json
import re
import sqlite3
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from threading import Event
from urllib.parse import urlparse

BASE = Path(__file__).resolve().parent
GROUPS_URL = "https://www.facebook.com/groups/joins/?nav_source=tab"
RESERVED = {"joins", "feed", "discover", "create", "notifications", "search", "your_groups"}
ANONYMOUS = re.compile(r"^(Anonymous post|Post anonymously|โพสต์แบบไม่ระบุตัวตน|โพสต์โดยไม่ระบุตัวตน|โพสต์โดยไม่เปิดเผยตัวตน|โพสต์แบบไม่เปิดเผยตัวตน)$", re.I)
ANONYMOUS_IDENTITY = re.compile(r"^(Anonymous (?:member|participant)|สมาชิกที่ไม่ระบุตัวตน|ผู้เข้าร่วมที่ไม่ระบุตัวตน|ผู้มีส่วนร่วมที่ไม่ระบุตัวตน|สมาชิกที่ไม่เปิดเผยตัวตน|ผู้เข้าร่วมที่ไม่เปิดเผยตัวตน)$", re.I)
CREATE_ANON = re.compile(r"^(Create anonymous post|สร้างโพสต์ที่ไม่ระบุตัวตน|สร้างโพสต์แบบไม่ระบุตัวตน|สร้างโพสต์โดยไม่ระบุตัวตน|สร้างโพสต์แบบไม่เปิดเผยตัวตน|สร้างโพสต์โดยไม่เปิดเผยตัวตน)$", re.I)
SUBMIT = re.compile(r"^(Post|Submit|โพสต์|ส่ง)$", re.I)
RATE_LIMIT = re.compile(r"we limit how often|going too fast|temporarily blocked|temporarily restricted|you can.t use this feature right now|จำกัดความถี่|จำกัดจำนวนครั้ง|จำกัดความสามารถ|ถูกบล็อกชั่วคราว|ถูกจำกัด.*ชั่วคราว|ไม่สามารถใช้ฟีเจอร์นี้ได้ในขณะนี้|เราจำกัดความถี่", re.I)
GROUP_PENDING_LIMIT = re.compile(r"^(?:You['’]re at the limit for pending content in this group\.?|You have reached the limit for pending (?:content|posts) in this group\.?|คุณมี(?:เนื้อหา|โพสต์)ที่รอ(?:การ)?อนุมัติในกลุ่มนี้(?:ครบ|ถึง)(?:จำนวน)?(?:ที่กำหนด|ขีดจำกัด)(?:แล้ว)?[.!]?)$", re.I)
PENDING = re.compile(r"pending (?:admin )?approval|waiting for (?:admin )?approval|submitted.*approval|post is pending|รอ(?:การ)?อนุมัติ|รอการตรวจสอบ|ส่ง.*ให้ผู้ดูแล.*ตรวจสอบ", re.I)
SUCCESS = re.compile(r"your post (?:has been |was )?(?:published|posted)|post (?:was |has been )?(?:published|posted)|โพสต์(?:ของคุณ)?(?:ถูก)?(?:เผยแพร่|แล้ว|สำเร็จ)", re.I)
SUBMITTED = re.compile(r"post (?:was |has been )?submitted|ส่งโพสต์(?:ของคุณ)?แล้ว", re.I)
BLOCK_RETRY = {"sending", "published", "pending", "submitted", "needs_review"}
STATUS_LABELS = {
    "published": "เผยแพร่แล้ว", "pending": "รออนุมัติ", "submitted": "ส่งแล้ว—ตรวจการเผยแพร่",
    "sending": "เริ่มส่ง—ต้องตรวจสอบ", "needs_review": "ต้องตรวจสอบก่อนส่งซ้ำ",
    "no_anonymous": "ข้าม: ไม่มี Anonymous post", "error": "ยังไม่ได้ส่ง: เกิดข้อผิดพลาด",
    "pending_limit": "ข้าม: โพสต์รออนุมัติเต็ม",
    "stopped": "หยุดก่อนส่ง", "restricted": "หยุด: Facebook จำกัดการใช้งาน",
}


class StopRequested(Exception):
    pass


class Restriction(Exception):
    pass


class CheckRequired(Exception):
    pass


class GroupPendingLimit(CheckRequired):
    pass


@dataclass(frozen=True)
class Group:
    url: str
    name: str


def canonical_group_url(url: str) -> str | None:
    p = urlparse(url)
    if p.scheme not in {"http", "https"} or (p.hostname or "").lower() not in {"facebook.com", "www.facebook.com", "m.facebook.com"}:
        return None
    parts = [s for s in p.path.split("/") if s]
    if len(parts) != 2 or parts[0] != "groups" or parts[1].lower() in RESERVED:
        return None
    if not re.fullmatch(r"[A-Za-z0-9._-]+", parts[1]):
        return None
    return f"https://www.facebook.com/groups/{parts[1]}/"


def campaign_id(message: str, image: Path | None) -> str:
    # The same content and image retain their history across restarts.
    h = hashlib.sha256(message.encode("utf-8"))
    h.update(b"\x00")
    # The image formula must not change, or already sent groups would be posted again.
    h.update(b"dataview:no-image:v1" if image is None else image.read_bytes())
    return h.hexdigest()




class Ledger:
    """Durable SQLite checkpoint BEFORE sending, so crashes do not cause retries."""
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.execute("""CREATE TABLE IF NOT EXISTS results (
            campaign TEXT NOT NULL, url TEXT NOT NULL, name TEXT NOT NULL,
            status TEXT NOT NULL, detail TEXT NOT NULL, updated TEXT NOT NULL,
            PRIMARY KEY(campaign, url))""")
        self.db.commit()

    def record(self, campaign: str, url: str) -> dict | None:
        row = self.db.execute("SELECT status, detail FROM results WHERE campaign=? AND url=?", (campaign, url)).fetchone()
        return dict(zip(("status", "detail"), row)) if row else None

    def status(self, campaign: str, url: str) -> str | None:
        row = self.db.execute("SELECT status FROM results WHERE campaign=? AND url=?", (campaign, url)).fetchone()
        return row[0] if row else None

    def set(self, campaign: str, group: Group, status: str, detail: str = ""):
        # Explicit columns also support databases from older releases.
        self.db.execute("INSERT OR REPLACE INTO results (campaign,url,name,status,detail,updated) VALUES (?, ?, ?, ?, ?, ?)",
                        (campaign, group.url, group.name, status, detail, datetime.now().astimezone().isoformat(timespec="seconds")))
        self.db.commit()

    def export(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(["campaign", "group_url", "group_name", "status", "detail", "updated"])
            for row in self.db.execute("SELECT campaign,url,name,status,detail,updated FROM results ORDER BY updated"):
                # Prevent a group name or page error from becoming an Excel formula.
                writer.writerow(["'" + str(v) if str(v).startswith(("=", "+", "-", "@")) else v for v in row])

    def close(self):
        self.db.close()

