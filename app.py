import hashlib
import os
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import pandas as pd
import streamlit as st

BASE = Path(__file__).parent
DB = BASE / "attendance.db"


def connect():
    con = sqlite3.connect(DB)
    con.execute("PRAGMA foreign_keys = ON")
    return con


def run(sql, params=()):
    with closing(connect()) as con, con:
        con.execute(sql, params)


def query(sql, params=()):
    with closing(connect()) as con:
        return pd.read_sql_query(sql, con, params=params)


def hash_password(password, salt=None):
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 100_000)
    return salt.hex() + ":" + digest.hex()


def check_password(password, stored):
    salt = bytes.fromhex(stored.split(":")[0])
    return hash_password(password, salt) == stored


def setup():
    with closing(connect()) as con, con:
        con.executescript((BASE / "schema.sql").read_text())
    if query("SELECT 1 FROM teachers").empty:
        run("INSERT INTO teachers VALUES (?, ?)", ("admin", hash_password("admin123")))


def login():
    st.subheader("Log in")
    role = st.radio("I am a", ["Teacher", "Student"], horizontal=True)
    with st.form("login"):
        user = st.text_input("Username" if role == "Teacher" else "Register number").strip()
        password = st.text_input("Password", type="password")
        if st.form_submit_button("Log in"):
            sql = ("SELECT password FROM teachers WHERE username = ?" if role == "Teacher"
                   else "SELECT password FROM students WHERE reg_no = ?")
            row = query(sql, (user,))
            if not row.empty and check_password(password, row.password[0]):
                st.session_state.user = (role, user)
                st.rerun()
            st.error("Wrong username or password.")


def dashboard():
    today = date.today().isoformat()
    total = query("SELECT COUNT(*) AS n FROM students").n[0]
    now = query("SELECT COALESCE(SUM(present), 0) AS p, COUNT(*) AS n FROM attendance WHERE day = ?", (today,))
    a, b, c = st.columns(3)
    a.metric("Students", int(total))
    b.metric("Present today", int(now.p[0]))
    c.metric("Absent today", int(now.n[0] - now.p[0]))

    classes = query("""
        SELECT s.class_name AS "Class",
               ROUND(100.0 * SUM(a.present) / COUNT(*), 1) AS "Attendance %"
        FROM attendance a JOIN students s USING (reg_no)
        GROUP BY s.class_name""")
    if classes.empty:
        st.info("No attendance yet. Add students, then mark attendance.")
        return
    st.subheader("Class percentage")
    st.bar_chart(classes, x="Class", y="Attendance %")

    report = query("""
        SELECT s.reg_no AS "Reg no", s.name AS "Name", s.class_name AS "Class",
               SUM(a.present) AS "Present", COUNT(a.day) AS "Days",
               ROUND(100.0 * SUM(a.present) / COUNT(a.day), 1) AS "Attendance %"
        FROM students s JOIN attendance a USING (reg_no)
        GROUP BY s.reg_no ORDER BY s.class_name, s.reg_no""")
    st.subheader("Student report")
    st.dataframe(report, hide_index=True)
    st.download_button("Download report (CSV)", report.to_csv(index=False), "attendance_report.csv")
    low = report[report["Attendance %"] < 75]
    if not low.empty:
        st.warning("Below 75%: " + ", ".join(low["Name"]))


def mark():
    classes = query("SELECT DISTINCT class_name FROM students ORDER BY class_name")
    if classes.empty:
        st.info("Add students first.")
        return
    class_name = st.selectbox("Class", classes.class_name)
    day = st.date_input("Date", date.today(), max_value=date.today()).isoformat()
    rows = query("""
        SELECT s.reg_no, s.name, COALESCE(a.present, 1) AS present
        FROM students s LEFT JOIN attendance a ON a.reg_no = s.reg_no AND a.day = ?
        WHERE s.class_name = ? ORDER BY s.reg_no""", (day, class_name))
    rows["present"] = rows["present"].astype(bool)
    edited = st.data_editor(
        rows, hide_index=True, disabled=["reg_no", "name"], key=f"{class_name}-{day}",
        column_config={"reg_no": "Reg no", "name": "Name", "present": "Present"})
    if st.button("Save attendance", type="primary"):
        for r in edited.itertuples():
            run("""INSERT INTO attendance VALUES (?, ?, ?)
                   ON CONFLICT(reg_no, day) DO UPDATE SET present = excluded.present""",
                (r.reg_no, day, int(r.present)))
        st.success(f"Saved. {edited.present.mean():.0%} present.")


def students():
    with st.form("add", clear_on_submit=True):
        reg = st.text_input("Register number").strip()
        name = st.text_input("Name").strip()
        class_name = st.text_input("Class (e.g. III AI&ML)").strip()
        password = st.text_input("Student password", type="password")
        if st.form_submit_button("Add student"):
            if not all([reg, name, class_name, password]):
                st.error("Fill in all four fields.")
            else:
                try:
                    run("INSERT INTO students VALUES (?, ?, ?, ?)",
                        (reg, name, class_name, hash_password(password)))
                    st.success(f"Added {name}.")
                except sqlite3.IntegrityError:
                    st.error("That register number already exists.")

    everyone = query('SELECT reg_no AS "Reg no", name AS "Name", class_name AS "Class" FROM students')
    st.dataframe(everyone, hide_index=True)
    if not everyone.empty:
        reg = st.selectbox("Remove a student", everyone["Reg no"])
        sure = st.checkbox("Also delete their attendance records")
        if st.button("Remove student", disabled=not sure):
            run("DELETE FROM students WHERE reg_no = ?", (reg,))
            st.rerun()


def student_view(reg):
    me = query("SELECT name, class_name FROM students WHERE reg_no = ?", (reg,))
    st.subheader(f"{me.name[0]}, {me.class_name[0]}")
    days = query('SELECT day AS "Date", present FROM attendance WHERE reg_no = ? ORDER BY day DESC', (reg,))
    if days.empty:
        st.info("No attendance marked yet.")
        return
    percent = 100 * days.present.mean()
    st.metric("Your attendance", f"{percent:.1f}%")
    st.progress(int(percent))
    if percent < 75:
        st.warning("You are below 75%.")
    days["Status"] = days.pop("present").map({1: "Present", 0: "Absent"})
    st.dataframe(days, hide_index=True)


st.set_page_config(page_title="Smart Attendance", page_icon="✅")
st.title("Smart Attendance Management System")
setup()

if "user" not in st.session_state:
    login()
else:
    role, username = st.session_state.user
    if st.sidebar.button("Log out"):
        del st.session_state.user
        st.rerun()
    if role == "Student":
        student_view(username)
    else:
        page = st.sidebar.radio("Menu", ["Dashboard", "Mark attendance", "Students"])
        {"Dashboard": dashboard, "Mark attendance": mark, "Students": students}[page]()
