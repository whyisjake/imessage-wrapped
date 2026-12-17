"""Builds throwaway Messages and Contacts databases. Never use real messages here."""

import importlib.util
import sqlite3
from pathlib import Path

APPLE_EPOCH_OFFSET = 978307200
GROUP, DIRECT = 43, 45


def load_script():
    """Import imessage-wrapped.py, whose name is not a valid module name."""
    path = Path(__file__).resolve().parent.parent / "imessage-wrapped.py"
    spec = importlib.util.spec_from_file_location("imessage_wrapped", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class MessageDB:
    def __init__(self, path, newer_columns=True):
        self.db = sqlite3.connect(path)
        self.newer_columns = newer_columns
        group_column = ", original_group_id TEXT" if newer_columns else ""
        address_column = ", destination_caller_id TEXT" if newer_columns else ""
        self.db.executescript(f"""
            CREATE TABLE message (date INTEGER, is_from_me INTEGER, service TEXT,
                associated_message_type INTEGER, associated_message_emoji TEXT,
                text TEXT, attributedBody BLOB, item_type INTEGER{address_column});
            CREATE TABLE handle (id TEXT, service TEXT);
            CREATE TABLE chat (style INTEGER, display_name TEXT{group_column});
            CREATE TABLE chat_handle_join (chat_id INTEGER, handle_id INTEGER);
            CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER, message_date INTEGER);
        """)

    def chat(self, *handles, style=None, name=None, group_id=None):
        """Add a chat with these phone numbers or emails. Returns its ID."""
        style = style or (DIRECT if len(handles) == 1 else GROUP)
        chat_id = self.db.execute(
            "INSERT INTO chat (style, display_name) VALUES (?, ?)", (style, name)).lastrowid
        if self.newer_columns:
            self.db.execute(
                "UPDATE chat SET original_group_id = ? WHERE ROWID = ?", (group_id, chat_id))
        for handle in handles:
            handle_id = self.db.execute("INSERT INTO handle (id) VALUES (?)", (handle,)).lastrowid
            self.db.execute("INSERT INTO chat_handle_join VALUES (?, ?)", (chat_id, handle_id))
        return chat_id

    def message(self, chat_id, when, sent=False, service="iMessage", kind=0, emoji=None,
                text=None, body=None, item_type=0, to=None):
        """Add a message at a local datetime."""
        date = (int(when.timestamp()) - APPLE_EPOCH_OFFSET) * 1_000_000_000
        message_id = self.db.execute(
            """INSERT INTO message (date, is_from_me, service, associated_message_type,
                associated_message_emoji, text, attributedBody, item_type)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (date, int(sent), service, kind, emoji, text, body, item_type)).lastrowid
        if to:
            self.db.execute(
                "UPDATE message SET destination_caller_id = ? WHERE ROWID = ?", (to, message_id))
        self.db.execute("INSERT INTO chat_message_join VALUES (?, ?, ?)", (chat_id, message_id, date))
        return message_id


def build_contacts(path, people):
    """people is [(first, last, [phones], [emails])]."""
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE ZABCDRECORD (Z_PK INTEGER PRIMARY KEY, ZFIRSTNAME TEXT, ZLASTNAME TEXT);
        CREATE TABLE ZABCDPHONENUMBER (ZOWNER INTEGER, ZFULLNUMBER TEXT);
        CREATE TABLE ZABCDEMAILADDRESS (ZOWNER INTEGER, ZADDRESS TEXT);
    """)
    for first, last, phones, emails in people:
        key = db.execute(
            "INSERT INTO ZABCDRECORD (ZFIRSTNAME, ZLASTNAME) VALUES (?, ?)", (first, last)).lastrowid
        db.executemany("INSERT INTO ZABCDPHONENUMBER VALUES (?, ?)", [(key, p) for p in phones])
        db.executemany("INSERT INTO ZABCDEMAILADDRESS VALUES (?, ?)", [(key, e) for e in emails])
    db.commit()
    db.close()
