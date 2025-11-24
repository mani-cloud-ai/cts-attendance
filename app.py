from __future__ import annotations

import datetime as dt
from functools import wraps
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

import pandas as pd
from flask import Flask, flash, jsonify, make_response, redirect, render_template, request, session, url_for

import db

# Central Time Zone (CST/CDT) for Houston, Texas
CENTRAL_TZ = ZoneInfo("America/Chicago")

app = Flask(__name__)
app.secret_key = "your-secret-key-change-this-in-production"  # Change this in production!
app.permanent_session_lifetime = dt.timedelta(minutes=15)  # 15-minute session expiration
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'

BASE_DIR = Path(__file__).resolve().parent
LOGO_DIR = BASE_DIR / "assets" / "images"
LOGO_EXTENSIONS = [".png", ".jpg", ".jpeg"]
LOGO_PATH = None
LOGO_EXISTS = False
for ext in LOGO_EXTENSIONS:
    potential_path = LOGO_DIR / f"logo{ext}"
    if potential_path.exists():
        LOGO_PATH = f"images/logo{ext}"
        LOGO_EXISTS = True
        break


def get_central_date() -> dt.date:
    """Get current date in Central Time Zone (CST/CDT)."""
    now_central = dt.datetime.now(CENTRAL_TZ)
    return now_central.date()


def recent_fridays(today: dt.date, weeks_back: int) -> list[dt.date]:
    """Generate list of recent Fridays up to weeks_back weeks."""
    fridays = []
    current = today
    # Find the most recent Friday
    days_since_friday = (current.weekday() - 4) % 7
    if days_since_friday == 0 and current.weekday() != 4:
        days_since_friday = 7
    current = current - dt.timedelta(days=days_since_friday)
    
    for _ in range(weeks_back):
        if current <= today:
            fridays.append(current)
        current = current - dt.timedelta(days=7)
    
    return fridays


def all_past_fridays(today: dt.date, weeks_back: int = 35) -> list[dt.date]:
    """Generate list of all past Fridays up to weeks_back weeks."""
    fridays = []
    current = today
    # Find the most recent Friday (or today if it's Friday)
    days_since_friday = (current.weekday() - 4) % 7
    if days_since_friday == 0 and current.weekday() != 4:
        days_since_friday = 7
    current = current - dt.timedelta(days=days_since_friday)
    
    # Generate weeks_back Fridays
    for _ in range(weeks_back):
        if current <= today:  # Only include past and today (if Friday)
            fridays.append(current)
        current = current - dt.timedelta(days=7)
    
    return fridays


def check_session_expiry():
    """Check if session has expired (15 minutes of inactivity)."""
    if "user" not in session:
        return False
    
    # Check if last_activity is set
    if "last_activity" not in session:
        # Set initial activity time
        session["last_activity"] = dt.datetime.now().isoformat()
        session.permanent = True
        return True
    
    # Check if session has expired
    last_activity = dt.datetime.fromisoformat(session["last_activity"])
    now = dt.datetime.now()
    time_diff = now - last_activity
    
    # If more than 15 minutes have passed, session expired
    if time_diff > dt.timedelta(minutes=15):
        return False
    
    # Update last activity time
    session["last_activity"] = now.isoformat()
    session.permanent = True
    return True


def login_required(f):
    """Decorator to require login for routes."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if "user" not in session:
            flash("Please log in to continue.", "info")
            return redirect(url_for("login"))
        
        # Check session expiration
        if not check_session_expiry():
            session.clear()
            flash("Your session has expired due to inactivity. Please log in again.", "warning")
            return redirect(url_for("login"))
        
        return f(*args, **kwargs)
    return decorated_function


def admin_required(f):
    """Decorator to require admin role for routes."""
    @wraps(f)
    @login_required
    def decorated_function(*args, **kwargs):
        if session.get("user", {}).get("role") != "admin":
            flash("Access denied. Admin privileges required.", "error")
            return redirect(url_for("attendance"))
        return f(*args, **kwargs)
    return decorated_function


@app.route("/")
def index():
    """Redirect to login or attendance based on auth status."""
    if "user" in session:
        # Check session expiration
        if check_session_expiry():
            return redirect(url_for("attendance"))
        else:
            session.clear()
            flash("Your session has expired. Please log in again.", "warning")
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    """Login page."""
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        
        user = db.authenticate(username, password)
        if user:
            session["user"] = dict(user)
            session["last_activity"] = dt.datetime.now().isoformat()
            session.permanent = True
            flash("Signed in successfully", "success")
            return redirect(url_for("attendance"))
        else:
            flash("Invalid username or password", "error")
    
    return render_template("login.html", logo_path=LOGO_PATH, logo_exists=LOGO_EXISTS)


@app.route("/logout")
def logout():
    """Logout and clear session."""
    # Get username for flash message before clearing
    username = session.get("user", {}).get("username", "User") if session.get("user") else "User"
    
    # Clear all session data
    session.clear()
    session.permanent = False
    
    # Create response and explicitly delete the session cookie
    response = make_response(redirect(url_for("login")))
    # Delete the session cookie by setting it to expire in the past
    response.set_cookie(
        app.config.get('SESSION_COOKIE_NAME', 'session'),
        '',
        expires=0,
        max_age=0,
        path=app.config.get('SESSION_COOKIE_PATH', '/'),
        domain=app.config.get('SESSION_COOKIE_DOMAIN', None),
        secure=app.config.get('SESSION_COOKIE_SECURE', False),
        httponly=app.config.get('SESSION_COOKIE_HTTPONLY', True),
        samesite=app.config.get('SESSION_COOKIE_SAMESITE', 'Lax')
    )
    
    flash("Signed out successfully", "info")
    return response


@app.route("/attendance", methods=["GET", "POST"])
@login_required
def attendance():
    """Mark attendance page."""
    user = session["user"]
    
    # Initialize database
    db.initialize_db()
    
    teacher_class_id = None
    if user["role"] == "teacher" and user.get("teacher_id"):
        teacher_class_id = db.get_teacher_class_id(user["teacher_id"])
    
    classes = db.fetch_classes()
    volunteer_class_row = next((c for c in classes if c["name"].strip().lower() == "volunteers"), None)
    if user["role"] == "admin" and not volunteer_class_row:
        volunteer_class_row = db.ensure_class("Volunteers", "Volunteer attendance", "")
        classes = db.fetch_classes()
    volunteer_class_id = volunteer_class_row["id"] if volunteer_class_row else None
    
    # For non-admin users (teachers), check if they have an assigned class first
    if user["role"] != "admin":
        if not teacher_class_id:
            flash("You are not linked to a class yet. Please contact an admin.", "warning")
            return render_template("attendance.html", 
                                 classes=[], 
                                 class_options={}, 
                                 user=user, 
                                 logo_path=LOGO_PATH, 
                                 logo_exists=LOGO_EXISTS,
                                 is_admin=False)
        # Teacher has an assigned class, so continue with that class
        selected_class_id = teacher_class_id
        selected_class_name = next((c["name"] for c in classes if c["id"] == teacher_class_id), "Your Class")
    else:
        # For admins, check if there are any classes
        if not classes:
            flash("No classes available yet. Please ask an admin to add classes first.", "info")
            return render_template("attendance.html", 
                                 classes=[], 
                                 class_options={}, 
                                 user=user, 
                                 logo_path=LOGO_PATH, 
                                 logo_exists=LOGO_EXISTS,
                                 is_admin=True)
    
    class_options = {c["name"]: c["id"] for c in classes}
    
    # Handle form submission
    if request.method == "POST":
        selected_class_id = int(request.form.get("class_id", 0))
        attendance_date_str = request.form.get("attendance_date")
        if not attendance_date_str:
            flash("Please select an attendance date", "error")
            return redirect(url_for("attendance"))
        attendance_date = dt.datetime.strptime(attendance_date_str, "%Y-%m-%d").date()
        
        records = []
        date_str = attendance_date.isoformat()
        
        # Process student attendance
        for key, value in request.form.items():
            if key.startswith("student_"):
                student_id = int(key.split("_")[1])
                status = "present" if value == "on" else "absent"
                records.append((
                    date_str,
                    selected_class_id,
                    "student",
                    student_id,
                    status,
                    None,
                    user["id"],
                ))
            elif key.startswith("volunteer_"):
                volunteer_id = int(key.split("_")[1])
                status = "present" if value == "on" else "absent"
                records.append((
                    date_str,
                    selected_class_id,
                    "volunteer",
                    volunteer_id,
                    status,
                    None,
                    user["id"],
                ))
        
        if records:
            db.record_attendance(records)
            flash("Attendance saved successfully!", "success")
            return redirect(url_for("attendance"))
    
    # GET request - display form (for admins, set selected class from query params)
    if user["role"] == "admin":
        selected_class_name = request.args.get("class", list(class_options.keys())[0] if class_options else None)
        selected_class_id = class_options.get(selected_class_name) if selected_class_name else None
        if not selected_class_id and class_options:
            selected_class_id = list(class_options.values())[0]
            selected_class_name = list(class_options.keys())[0]
    # For teachers, selected_class_id and selected_class_name are already set above
    
    today = get_central_date()
    
    if user["role"] == "admin":
        # Generate all past Fridays (up to 35 weeks back)
        all_fridays = all_past_fridays(today, weeks_back=35)
        # Get selected date from query param or form, default to most recent Friday
        selected_date_str = request.args.get("date") or request.form.get("attendance_date")
        if selected_date_str:
            try:
                attendance_date = dt.datetime.strptime(selected_date_str, "%Y-%m-%d").date()
                # Validate it's a Friday and not in the future
                if attendance_date.weekday() != 4 or attendance_date > today:
                    attendance_date = all_fridays[0] if all_fridays else today
            except (ValueError, TypeError):
                attendance_date = all_fridays[0] if all_fridays else today
        else:
            attendance_date = all_fridays[0] if all_fridays else today
    else:
        if today.weekday() != 4:
            flash("Attendance can only be recorded on Fridays. Please contact an admin for adjustments.", "warning")
            return render_template("attendance.html", user=user, logo_path=LOGO_PATH, logo_exists=LOGO_EXISTS)
        attendance_date = today
    
    is_volunteer_attendance = volunteer_class_id is not None and selected_class_id == volunteer_class_id
    
    if is_volunteer_attendance:
        students = []
        volunteers = db.list_volunteers()
    else:
        students = db.list_students(selected_class_id)
        volunteers = []
    
    date_str = attendance_date.isoformat()
    existing_status_map = {}
    if selected_class_id:
        existing_status_map = db.get_attendance_status_map(selected_class_id, date_str)
        # Debug: Log the status map to help troubleshoot
        if existing_status_map:
            print(f"DEBUG: Found {len(existing_status_map)} attendance records for class {selected_class_id} on {date_str}")
        else:
            print(f"DEBUG: No attendance records found for class {selected_class_id} on {date_str}")
    
    return render_template(
        "attendance.html",
        user=user,
        logo_path=LOGO_PATH,
        logo_exists=LOGO_EXISTS,
        classes=classes,
        class_options=class_options,
        selected_class_id=selected_class_id,
        selected_class_name=selected_class_name,
        is_admin=user["role"] == "admin",
        today=today,
        attendance_date=attendance_date,
        all_fridays=all_past_fridays(today, weeks_back=35) if user["role"] == "admin" else [],
        students=students,
        volunteers=volunteers,
        existing_status_map=existing_status_map,
        date_str=date_str,
    )


@app.route("/dashboard")
@login_required
def dashboard():
    """Attendance dashboard page."""
    user = session["user"]
    classes = db.fetch_classes()
    
    selected_class_id = None
    class_filter_label = "All"
    
    if user["role"] == "admin":
        class_filter_label = request.args.get("class", "All")
        if class_filter_label != "All":
            class_lookup = {c["name"]: c["id"] for c in classes}
            selected_class_id = class_lookup.get(class_filter_label)
    else:
        if not user.get("teacher_id"):
            flash("You are not linked to a class yet. Please contact an admin.", "warning")
            return redirect(url_for("attendance"))
        teacher_class_id = db.get_teacher_class_id(user["teacher_id"])
        if not teacher_class_id:
            flash("No class assignment found for you. Please contact an admin.", "warning")
            return redirect(url_for("attendance"))
        selected_class_id = teacher_class_id
        class_filter_label = next((c["name"] for c in classes if c["id"] == teacher_class_id), "Your Class")
    
    start_date_str = request.args.get("start_date", (get_central_date() - dt.timedelta(days=30)).isoformat())
    end_date_str = request.args.get("end_date", get_central_date().isoformat())
    start_date = dt.datetime.strptime(start_date_str, "%Y-%m-%d").date()
    end_date = dt.datetime.strptime(end_date_str, "%Y-%m-%d").date()
    
    # Check if selected class is "Volunteers"
    is_volunteers_class = False
    if selected_class_id:
        volunteer_class_row = next((c for c in classes if c["name"].strip().lower() == "volunteers" and c["id"] == selected_class_id), None)
        is_volunteers_class = volunteer_class_row is not None
    
    # Fetch attendance data
    attendance_data = db.fetch_attendance(
        class_id=selected_class_id,
        start_date=start_date.isoformat(),
        end_date=end_date.isoformat()
    )
    
    # Filter by person_type
    if is_volunteers_class:
        attendance_data = [a for a in attendance_data if a.get("person_type") == "volunteer"]
    else:
        attendance_data = [a for a in attendance_data if a.get("person_type") == "student"]
    
    if not attendance_data:
        return render_template(
            "dashboard.html",
            user=user,
            logo_path=LOGO_PATH,
            logo_exists=LOGO_EXISTS,
            classes=classes,
            class_filter_label=class_filter_label,
            is_admin=user["role"] == "admin",
            start_date=start_date,
            end_date=end_date,
            pivot_data=None,
        )
    
    # Build records
    records = []
    classes_map = {c["id"]: c["name"] for c in classes}
    
    if is_volunteers_class:
        volunteers = db.list_volunteers()
        volunteers_map = {v["id"]: v for v in volunteers}
        for att in attendance_data:
            vol = volunteers_map.get(att["person_id"])
            if vol:
                records.append({
                    "student_name": f"{vol['first_name']} {vol['last_name']}",
                    "class_name": classes_map.get(att["class_id"], "Unknown"),
                    "attendance_date": att["attendance_date"],
                    "status": att["status"].capitalize()
                })
    else:
        all_students = db.list_students()
        students_map = {s["id"]: s for s in all_students}
        for att in attendance_data:
            student = students_map.get(att["person_id"])
            if student:
                records.append({
                    "student_name": f"{student['first_name']} {student['last_name']}",
                    "class_name": classes_map.get(att["class_id"], "Unknown"),
                    "attendance_date": att["attendance_date"],
                    "status": att["status"].capitalize()
                })
    
    if not records:
        return render_template(
            "dashboard.html",
            user=user,
            logo_path=LOGO_PATH,
            logo_exists=LOGO_EXISTS,
            classes=classes,
            class_filter_label=class_filter_label,
            is_admin=user["role"] == "admin",
            start_date=start_date,
            end_date=end_date,
            pivot_data=None,
        )
    
    # Create pivot table
    df = pd.DataFrame(records)
    df = df.sort_values(["class_name", "student_name"])
    df["attendance_date"] = pd.to_datetime(df["attendance_date"]).dt.date
    
    pivot_df = df.pivot_table(
        index=["student_name", "class_name"],
        columns="attendance_date",
        values="status",
        aggfunc="first",
        fill_value=""
    )
    
    pivot_df = pivot_df.reset_index()
    date_cols_sorted = sorted([col for col in pivot_df.columns if col not in ["student_name", "class_name"]])
    pivot_df = pivot_df[["student_name", "class_name"] + date_cols_sorted]
    
    # Convert to dict for template
    pivot_data = {
        "columns": [col.strftime("%Y-%m-%d") if isinstance(col, dt.date) else str(col) for col in pivot_df.columns],
        "rows": pivot_df.values.tolist()
    }
    
    return render_template(
        "dashboard.html",
        user=user,
        logo_path=LOGO_PATH,
        logo_exists=LOGO_EXISTS,
        classes=classes,
        class_filter_label=class_filter_label,
        is_admin=user["role"] == "admin",
        start_date=start_date,
        end_date=end_date,
        pivot_data=pivot_data,
    )


@app.route("/setup")
@admin_required
def setup():
    """Setup & Configuration page."""
    user = session["user"]
    tab = request.args.get("tab", "classes")
    
    classes = db.fetch_classes()
    class_options = {c["name"]: c["id"] for c in classes}
    
    return render_template(
        "setup.html",
        user=user,
        logo_path=LOGO_PATH,
        logo_exists=LOGO_EXISTS,
        tab=tab,
        classes=classes,
        class_options=class_options,
        teachers=db.list_teachers(),
        students=db.list_students(),
        volunteers=db.list_volunteers(),
        users=db.list_users(),
        show_maintenance=user.get("username") == "admin",
    )


# Setup routes for CRUD operations
@app.route("/setup/classes/add", methods=["POST"])
@admin_required
def add_class():
    """Add a new class."""
    name = request.form.get("name", "").strip()
    description = request.form.get("description", "").strip()
    schedule = request.form.get("schedule", "").strip()
    
    if name:
        if db.add_class(name, description, schedule):
            flash("Class added successfully!", "success")
        else:
            flash("Class name already exists", "error")
    else:
        flash("Class name is required", "error")
    
    return redirect(url_for("setup", tab="classes"))


@app.route("/setup/classes/update/<int:class_id>", methods=["POST"])
@admin_required
def update_class_route(class_id):
    """Update a class."""
    name = request.form.get("name", "").strip()
    description = request.form.get("description", "").strip()
    schedule = request.form.get("schedule", "").strip()
    
    if name:
        if db.update_class(class_id, name, description, schedule):
            flash("Class updated successfully!", "success")
        else:
            flash("Class name already exists", "error")
    else:
        flash("Class name is required", "error")
    
    return redirect(url_for("setup", tab="classes"))


@app.route("/setup/classes/delete/<int:class_id>", methods=["POST"])
@admin_required
def delete_class_route(class_id):
    """Delete a class."""
    if db.delete_class(class_id):
        flash("Class deleted successfully!", "success")
    else:
        flash("Failed to delete class", "error")
    
    return redirect(url_for("setup", tab="classes"))


@app.route("/setup/teachers/add", methods=["POST"])
@admin_required
def add_teacher():
    """Add a new teacher."""
    first_name = request.form.get("first_name", "").strip()
    last_name = request.form.get("last_name", "").strip()
    email = request.form.get("email", "").strip()
    phone = request.form.get("phone", "").strip()
    class_name = request.form.get("class_name", "").strip()
    
    class_id = None
    if class_name and class_name != "Unassigned":
        class_id_str = request.form.get("class_id", "")
        if class_id_str:
            try:
                class_id = int(class_id_str)
            except ValueError:
                class_id = None
    
    if first_name and last_name:
        teacher_id = db.add_teacher(first_name, last_name, email, phone, class_id)
        flash(f"Teacher added successfully! (ID: {teacher_id}). Don't forget to create a user account if needed.", "success")
    else:
        flash("First and last name are required", "error")
    
    return redirect(url_for("setup", tab="teachers"))


@app.route("/setup/teachers/update/<int:teacher_id>", methods=["POST"])
@admin_required
def update_teacher_route(teacher_id):
    """Update a teacher."""
    first_name = request.form.get("first_name", "").strip()
    last_name = request.form.get("last_name", "").strip()
    email = request.form.get("email", "").strip()
    phone = request.form.get("phone", "").strip()
    class_name = request.form.get("class_name", "").strip()
    
    class_id = None
    if class_name and class_name != "Unassigned":
        class_id_str = request.form.get("class_id", "")
        if class_id_str:
            try:
                class_id = int(class_id_str)
            except ValueError:
                class_id = None
    
    if first_name and last_name:
        if db.update_teacher(teacher_id, first_name, last_name, email, phone, class_id):
            flash("Teacher updated successfully!", "success")
        else:
            flash("Failed to update teacher", "error")
    else:
        flash("First and last name are required", "error")
    
    return redirect(url_for("setup", tab="teachers"))


@app.route("/setup/teachers/delete/<int:teacher_id>", methods=["POST"])
@admin_required
def delete_teacher_route(teacher_id):
    """Delete a teacher."""
    if db.delete_teacher(teacher_id):
        flash("Teacher deleted successfully!", "success")
    else:
        flash("Failed to delete teacher", "error")
    
    return redirect(url_for("setup", tab="teachers"))


@app.route("/setup/students/add", methods=["POST"])
@admin_required
def add_student():
    """Add a new student."""
    first_name = request.form.get("first_name", "").strip()
    last_name = request.form.get("last_name", "").strip()
    tamil_name = request.form.get("tamil_name", "").strip()
    class_id = int(request.form.get("class_id"))
    status = request.form.get("status", "active")
    
    if first_name and last_name and class_id:
        db.add_student(first_name, last_name, tamil_name, class_id, status)
        flash("Student added successfully!", "success")
    else:
        flash("Please fill in all required fields", "error")
    
    return redirect(url_for("setup", tab="students"))


@app.route("/setup/students/update/<int:student_id>", methods=["POST"])
@admin_required
def update_student_route(student_id):
    """Update a student."""
    first_name = request.form.get("first_name", "").strip()
    last_name = request.form.get("last_name", "").strip()
    tamil_name = request.form.get("tamil_name", "").strip()
    class_id = int(request.form.get("class_id"))
    status = request.form.get("status", "active")
    
    if first_name and last_name:
        if db.update_student(student_id, first_name, last_name, tamil_name, class_id, status):
            flash("Student updated successfully!", "success")
        else:
            flash("Failed to update student", "error")
    else:
        flash("First and last name are required", "error")
    
    return redirect(url_for("setup", tab="students"))


@app.route("/setup/students/delete/<int:student_id>", methods=["POST"])
@admin_required
def delete_student_route(student_id):
    """Delete a student."""
    if db.delete_student(student_id):
        flash("Student deleted successfully!", "success")
    else:
        flash("Failed to delete student", "error")
    
    return redirect(url_for("setup", tab="students"))


@app.route("/setup/volunteers/add", methods=["POST"])
@admin_required
def add_volunteer():
    """Add a new volunteer."""
    first_name = request.form.get("first_name", "").strip()
    last_name = request.form.get("last_name", "").strip()
    email = request.form.get("email", "").strip()
    phone = request.form.get("phone", "").strip()
    
    if first_name and last_name:
        db.add_volunteer(first_name, last_name, email, phone, None)
        flash("Volunteer added successfully!", "success")
    else:
        flash("First and last name are required", "error")
    
    return redirect(url_for("setup", tab="volunteers"))


@app.route("/setup/volunteers/update/<int:volunteer_id>", methods=["POST"])
@admin_required
def update_volunteer_route(volunteer_id):
    """Update a volunteer."""
    first_name = request.form.get("first_name", "").strip()
    last_name = request.form.get("last_name", "").strip()
    email = request.form.get("email", "").strip()
    phone = request.form.get("phone", "").strip()
    
    if first_name and last_name:
        if db.update_volunteer(volunteer_id, first_name, last_name, email, phone):
            flash("Volunteer updated successfully!", "success")
        else:
            flash("Failed to update volunteer", "error")
    else:
        flash("First and last name are required", "error")
    
    return redirect(url_for("setup", tab="volunteers"))


@app.route("/setup/volunteers/delete/<int:volunteer_id>", methods=["POST"])
@admin_required
def delete_volunteer_route(volunteer_id):
    """Delete a volunteer."""
    if db.delete_volunteer(volunteer_id):
        flash("Volunteer deleted successfully!", "success")
    else:
        flash("Failed to delete volunteer", "error")
    
    return redirect(url_for("setup", tab="volunteers"))


@app.route("/setup/users/add", methods=["POST"])
@admin_required
def add_user_route():
    """Add a new user."""
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    role = request.form.get("role", "teacher")
    teacher_label = request.form.get("teacher_label", "").strip()
    
    if not username or not password:
        flash("Username and password required", "error")
        return redirect(url_for("setup", tab="users"))
    
    if role == "teacher" and teacher_label == "None":
        flash("Teacher users must be linked to a teacher profile", "error")
        return redirect(url_for("setup", tab="users"))
    
    teacher_id = None
    if role == "teacher" and teacher_label != "None":
        # Extract teacher ID from label like "John Doe (id 5)"
        try:
            teacher_id = int(teacher_label.split("(id ")[1].rstrip(")"))
        except (IndexError, ValueError):
            flash("Invalid teacher selection", "error")
            return redirect(url_for("setup", tab="users"))
    
    if db.add_user(username, password, role, teacher_id):
        flash("User created successfully!", "success")
    else:
        flash("Username already exists", "error")
    
    return redirect(url_for("setup", tab="users"))


@app.route("/setup/users/update/<int:user_id>", methods=["POST"])
@admin_required
def update_user_route(user_id):
    """Update a user."""
    username = request.form.get("username", "").strip()
    role = request.form.get("role", "teacher")
    teacher_label = request.form.get("teacher_label", "").strip()
    password = request.form.get("password", "").strip()
    
    if not username:
        flash("Username is required", "error")
        return redirect(url_for("setup", tab="users"))
    
    if role == "teacher" and teacher_label == "None":
        flash("Teacher users must be linked to a teacher profile", "error")
        return redirect(url_for("setup", tab="users"))
    
    teacher_id = None
    if role == "teacher" and teacher_label != "None":
        try:
            teacher_id = int(teacher_label.split("(id ")[1].rstrip(")"))
        except (IndexError, ValueError):
            flash("Invalid teacher selection", "error")
            return redirect(url_for("setup", tab="users"))
    
    password_to_update = password if password else None
    
    if db.update_user(user_id, username, role, teacher_id, password_to_update):
        flash("User updated successfully!", "success")
    else:
        flash("Username already exists or update failed", "error")
    
    return redirect(url_for("setup", tab="users"))


@app.route("/setup/users/delete/<int:user_id>", methods=["POST"])
@admin_required
def delete_user_route(user_id):
    """Delete a user."""
    user_data = db.get_user_by_id(user_id)
    if user_data and user_data.get("username", "").lower() == "admin":
        flash("The 'admin' user cannot be deleted.", "warning")
    else:
        if db.delete_user(user_id):
            flash("User deleted successfully!", "success")
        else:
            flash("Failed to delete user", "error")
    
    return redirect(url_for("setup", tab="users"))


@app.route("/session/ping", methods=["POST"])
def session_ping():
    """Endpoint to ping and update session activity."""
    if "user" not in session:
        # Not logged in - return 200 (not an error, just no active session)
        return jsonify({"status": "not_logged_in"}), 200
    
    # Update last activity
    if check_session_expiry():
        return jsonify({"status": "active"}), 200
    else:
        session.clear()
        # Session expired - return 200 with expired status (client will handle redirect)
        return jsonify({"status": "expired"}), 200


@app.route("/setup/maintenance/truncate", methods=["POST"])
@admin_required
def truncate_table_route():
    """Truncate a table (maintenance)."""
    user = session["user"]
    if user.get("username") != "admin":
        flash("Access denied. Only master admin can perform maintenance.", "error")
        return redirect(url_for("setup"))
    
    table_name = request.form.get("table_name", "").strip()
    confirm = request.form.get("confirm", "").strip()
    
    if confirm.upper() != "CLEAR":
        flash("Confirmation text mismatch. Please type CLEAR to proceed.", "error")
        return redirect(url_for("setup", tab="maintenance"))
    
    try:
        db.truncate_table(table_name)
        flash(f"Cleared table: {table_name}", "success")
        if table_name == "users":
            flash("Default admin user recreated: admin / admin123", "info")
    except Exception as e:
        flash(f"Failed to clear table: {e}", "error")
    
    return redirect(url_for("setup", tab="maintenance"))


if __name__ == "__main__":
    db.initialize_db()
    app.run(debug=False, host='0.0.0.0', port=7860)

