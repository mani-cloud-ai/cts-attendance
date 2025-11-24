from __future__ import annotations

import bcrypt
import os
from contextlib import contextmanager
from datetime import datetime
from typing import Optional, Any, Generator
from functools import lru_cache

try:
    from supabase import create_client, Client
    from postgrest.exceptions import APIError
except ImportError:
    create_client = None
    Client = None
    APIError = Exception

try:
    import psycopg2
    from psycopg2.extras import RealDictCursor
except ImportError:
    psycopg2 = None
    RealDictCursor = None

# Supabase configuration
SUPABASE_URL = os.getenv("SUPABASE_URL", "")
SUPABASE_KEY = os.getenv("SUPABASE_KEY", "")
# For direct PostgreSQL connection (used for complex queries)
SUPABASE_DB_URL = os.getenv("SUPABASE_DB_URL", "")  # postgresql://postgres:[password]@[host]:[port]/postgres

# Global Supabase client (initialized on first use)
_supabase_client: Optional[Client] = None


@lru_cache(maxsize=1)
def get_supabase() -> Client:
    """Get or create Supabase client."""
    global _supabase_client
    
    if _supabase_client is not None:
        return _supabase_client
    
    if not SUPABASE_URL or not SUPABASE_KEY:
        raise RuntimeError(
            "Supabase credentials not configured. "
            "Please set SUPABASE_URL and SUPABASE_KEY environment variables."
        )
    
    if create_client is None:
        raise RuntimeError(
            "Supabase client not available. Install it with: pip install supabase"
        )
    
    _supabase_client = create_client(SUPABASE_URL, SUPABASE_KEY)
    return _supabase_client


@contextmanager
def get_connection() -> Generator[Any, None, None]:
    """Get a direct PostgreSQL connection for complex queries.
    
    This is used for pandas read_sql_query and other operations
    that need raw SQL access.
    
    Note: This is optional. If SUPABASE_DB_URL is not set, the dashboard
    will use Supabase client instead (slower but works without direct DB access).
    """
    if not SUPABASE_DB_URL:
        raise RuntimeError(
            "SUPABASE_DB_URL not configured. "
            "Set it to your Supabase PostgreSQL connection string for direct database access. "
            "The app can work without it, but some features may be slower."
        )
    
    if psycopg2 is None:
        raise RuntimeError(
            "psycopg2 not available. Install it with: pip install psycopg2-binary"
        )
    
    conn = psycopg2.connect(SUPABASE_DB_URL)
    conn.set_session(autocommit=False)
    try:
        yield conn
    finally:
        conn.close()


def initialize_db() -> None:
    """Initialize database tables in Supabase."""
    supabase = get_supabase()
    
    # Create tables using Supabase SQL editor or migration
    # For now, we'll assume tables are created via Supabase dashboard or migration
    # This function ensures the default admin user exists
    
    # Seed a default admin if none exists
    if not get_user_by_username("admin"):
        add_user("admin", "admin123", role="admin")


def hash_password(password: str) -> str:
    """Hash password using bcrypt for secure storage."""
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    """Verify password against bcrypt hash. Also handles legacy SHA256 hashes for migration."""
    try:
        # Try bcrypt first (new format)
        if password_hash.startswith("$2b$") or password_hash.startswith("$2a$"):
            return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
        # Legacy SHA256 support (for migration)
        import hashlib
        legacy_hash = hashlib.sha256(password.encode("utf-8")).hexdigest()
        if password_hash == legacy_hash:
            # Auto-upgrade to bcrypt on next successful login
            return True
        return False
    except Exception:
        return False


def migrate_password_hash(username: str, password: str) -> None:
    """Migrate a user's password from SHA256 to bcrypt."""
    user = get_user_by_username(username)
    if not user:
        return
    # Check if it's still using SHA256 (not bcrypt)
    if not (user["password_hash"].startswith("$2b$") or user["password_hash"].startswith("$2a$")):
        new_hash = hash_password(password)
        supabase = get_supabase()
        supabase.table("users").update({"password_hash": new_hash}).eq("username", username.strip().lower()).execute()


def add_user(username: str, password: str, role: str, teacher_id: Optional[int] = None) -> bool:
    password_hash = hash_password(password)
    try:
        supabase = get_supabase()
        supabase.table("users").insert({
            "username": username.strip().lower(),
            "password_hash": password_hash,
            "role": role,
            "teacher_id": teacher_id
        }).execute()
        return True
    except APIError as e:
        # Check if it's a unique constraint violation
        if "duplicate" in str(e).lower() or "unique" in str(e).lower():
            return False
        raise
    except Exception:
        return False


def get_user_by_username(username: str) -> Optional[dict]:
    supabase = get_supabase()
    result = supabase.table("users").select("*").eq("username", username.strip().lower()).execute()
    if result.data:
        return result.data[0]
    return None


def authenticate(username: str, password: str) -> Optional[dict]:
    user = get_user_by_username(username)
    if not user:
        return None
    if verify_password(password, user["password_hash"]):
        # Auto-migrate legacy SHA256 passwords to bcrypt
        migrate_password_hash(username, password)
        return user
    return None


def fetch_classes() -> list[dict]:
    supabase = get_supabase()
    result = supabase.table("classes").select("*").order("name").execute()
    return result.data if result.data else []


def add_class(name: str, description: str = "", schedule: str = "") -> bool:
    try:
        supabase = get_supabase()
        supabase.table("classes").insert({
            "name": name.strip(),
            "description": description.strip(),
            "schedule": schedule.strip()
        }).execute()
        return True
    except APIError as e:
        if "duplicate" in str(e).lower() or "unique" in str(e).lower():
            return False
        raise
    except Exception:
        return False


def add_teacher(first_name: str, last_name: str, email: str, phone: str, class_id: Optional[int]) -> int:
    supabase = get_supabase()
    result = supabase.table("teachers").insert({
        "first_name": first_name.strip(),
        "last_name": last_name.strip(),
        "email": email.strip(),
        "phone": phone.strip(),
        "class_id": class_id
    }).execute()
    if result.data:
        return result.data[0]["id"]
    raise RuntimeError("Failed to insert teacher")


def list_teachers() -> list[dict]:
    supabase = get_supabase()
    # Use a join query via RPC or fetch separately and join
    # For simplicity, we'll fetch teachers and classes separately and join in Python
    teachers_result = supabase.table("teachers").select("*").order("last_name").execute()
    classes_result = supabase.table("classes").select("id, name").execute()
    
    classes_map = {c["id"]: c["name"] for c in (classes_result.data or [])}
    
    teachers = teachers_result.data or []
    for teacher in teachers:
        teacher["class_name"] = classes_map.get(teacher.get("class_id"))
    
    return teachers


def add_student(first_name: str, last_name: str, tamil_name: str, class_id: int, status: str = "active") -> int:
    supabase = get_supabase()
    result = supabase.table("students").insert({
        "first_name": first_name.strip(),
        "last_name": last_name.strip(),
        "tamil_name": tamil_name.strip(),
        "class_id": class_id,
        "status": status
    }).execute()
    if result.data:
        return result.data[0]["id"]
    raise RuntimeError("Failed to insert student")


def list_students(class_id: Optional[int] = None) -> list[dict]:
    supabase = get_supabase()
    # Use a join query - Supabase supports this with proper foreign key relationships
    if class_id:
        result = supabase.table("students").select("*, classes!inner(name)").eq("class_id", class_id).order("last_name").execute()
    else:
        result = supabase.table("students").select("*, classes(name)").order("last_name").execute()
    
    students = result.data or []
    
    # Flatten the nested class name
    for student in students:
        if student.get("classes"):
            if isinstance(student["classes"], list) and len(student["classes"]) > 0:
                student["class_name"] = student["classes"][0].get("name")
            elif isinstance(student["classes"], dict):
                student["class_name"] = student["classes"].get("name")
            else:
                student["class_name"] = None
        else:
            student["class_name"] = None
    
    return students


def add_volunteer(first_name: str, last_name: str, email: str, phone: str, class_id: Optional[int]) -> int:
    supabase = get_supabase()
    result = supabase.table("volunteers").insert({
        "first_name": first_name.strip(),
        "last_name": last_name.strip(),
        "email": email.strip(),
        "phone": phone.strip(),
        "class_id": class_id
    }).execute()
    if result.data:
        return result.data[0]["id"]
    raise RuntimeError("Failed to insert volunteer")


def list_volunteers(class_id: Optional[int] = None) -> list[dict]:
    supabase = get_supabase()
    if class_id:
        result = supabase.table("volunteers").select("*, classes!inner(name)").eq("class_id", class_id).order("last_name").execute()
    else:
        result = supabase.table("volunteers").select("*, classes(name)").order("last_name").execute()
    
    volunteers = result.data or []
    
    # Flatten the nested class name
    for volunteer in volunteers:
        if volunteer.get("classes"):
            if isinstance(volunteer["classes"], list) and len(volunteer["classes"]) > 0:
                volunteer["class_name"] = volunteer["classes"][0].get("name")
            elif isinstance(volunteer["classes"], dict):
                volunteer["class_name"] = volunteer["classes"].get("name")
            else:
                volunteer["class_name"] = None
        else:
            volunteer["class_name"] = None
    
    return volunteers


def record_attendance(records: list[tuple[str, int, str, int, str, Optional[str], Optional[int]]]) -> None:
    if not records:
        return
    
    supabase = get_supabase()
    attendance_records = []
    
    for (
        attendance_date,
        class_id,
        person_type,
        person_id,
        status,
        notes,
        recorded_by,
    ) in records:
        attendance_records.append({
            "attendance_date": attendance_date,
            "class_id": class_id,
            "person_type": person_type,
            "person_id": person_id,
            "status": status,
            "notes": notes,
            "recorded_by": recorded_by,
        })
    
    # Use upsert to handle conflicts (INSERT ... ON CONFLICT DO UPDATE)
    # Supabase upsert uses the unique constraint automatically
    for record in attendance_records:
        try:
            # Try insert first
            supabase.table("attendance").insert(record).execute()
        except Exception:
            # If it fails (duplicate), update instead
            supabase.table("attendance").update({
                "status": record["status"],
                "notes": record["notes"],
                "recorded_by": record["recorded_by"]
            }).eq("attendance_date", record["attendance_date"])\
              .eq("class_id", record["class_id"])\
              .eq("person_type", record["person_type"])\
              .eq("person_id", record["person_id"])\
              .execute()


def fetch_attendance(class_id: Optional[int] = None, start_date: Optional[str] = None, end_date: Optional[str] = None) -> list[dict]:
    supabase = get_supabase()
    query = supabase.table("attendance").select("*")
    
    if class_id:
        query = query.eq("class_id", class_id)
    if start_date:
        query = query.gte("attendance_date", start_date)
    if end_date:
        query = query.lte("attendance_date", end_date)
    
    result = query.order("attendance_date", desc=True).execute()
    return result.data or []


def get_attendance_status_map(class_id: int, attendance_date: str) -> dict[tuple[str, int], str]:
    """Get attendance status map for a specific class and date.
    
    Args:
        class_id: The class ID
        attendance_date: Date in ISO format (YYYY-MM-DD)
    
    Returns:
        Dictionary mapping (person_type, person_id) tuples to status strings
    """
    supabase = get_supabase()
    
    # Ensure date is in correct format (YYYY-MM-DD)
    if isinstance(attendance_date, str):
        # Already a string, use as is
        date_str = attendance_date
    else:
        # Convert date object to ISO format
        date_str = attendance_date.isoformat() if hasattr(attendance_date, 'isoformat') else str(attendance_date)
    
    try:
        # Query attendance records - Supabase expects date as string in YYYY-MM-DD format
        result = supabase.table("attendance").select("person_type, person_id, status").eq("class_id", class_id).eq("attendance_date", date_str).execute()
        
        status_map = {}
        if result.data:
            for row in result.data:
                # Ensure we have the required fields
                if "person_type" in row and "person_id" in row and "status" in row:
                    # Create tuple key: (person_type, person_id)
                    # Convert person_id to int to match the template lookup
                    person_id = int(row["person_id"])
                    key = (str(row["person_type"]), person_id)
                    status_map[key] = str(row["status"])
        
        return status_map
    except Exception as e:
        # Log error but return empty map to prevent template errors
        print(f"Error fetching attendance status map: {e}")
        print(f"  class_id: {class_id}, attendance_date: {date_str}")
        return {}


def list_users() -> list[dict]:
    supabase = get_supabase()
    # Fetch users with teacher info
    result = supabase.table("users").select("id, username, role, teacher_id, teachers(first_name, last_name)").order("username").execute()
    
    users = result.data or []
    for user in users:
        if user.get("teachers"):
            teacher = user["teachers"][0] if isinstance(user["teachers"], list) else user["teachers"]
            user["teacher_name"] = f"{teacher.get('first_name', '')} {teacher.get('last_name', '')}".strip()
        else:
            user["teacher_name"] = None
    
    return users


def get_teacher_class_id(teacher_id: int) -> Optional[int]:
    supabase = get_supabase()
    result = supabase.table("teachers").select("class_id").eq("id", teacher_id).execute()
    if result.data:
        return result.data[0].get("class_id")
    return None


def get_class_by_name(name: str) -> Optional[dict]:
    supabase = get_supabase()
    result = supabase.table("classes").select("*").ilike("name", name.strip().lower()).execute()
    if result.data:
        # Find exact match (case-insensitive)
        for row in result.data:
            if row["name"].lower() == name.strip().lower():
                return row
    return None


def ensure_class(name: str, description: str = "", schedule: str = "") -> dict:
    existing = get_class_by_name(name)
    if existing:
        return existing
    add_class(name, description, schedule)
    # Fetch again to return the created row
    created = get_class_by_name(name)
    if not created:
        raise RuntimeError(f"Failed to ensure class '{name}'")
    return created


def get_class_by_id(class_id: int) -> Optional[dict]:
    supabase = get_supabase()
    result = supabase.table("classes").select("*").eq("id", class_id).execute()
    if result.data:
        return result.data[0]
    return None


def update_class(class_id: int, name: str, description: str = "", schedule: str = "") -> bool:
    try:
        supabase = get_supabase()
        supabase.table("classes").update({
            "name": name.strip(),
            "description": description.strip(),
            "schedule": schedule.strip()
        }).eq("id", class_id).execute()
        return True
    except APIError as e:
        if "duplicate" in str(e).lower() or "unique" in str(e).lower():
            return False
        raise
    except Exception:
        return False


def delete_class(class_id: int) -> bool:
    supabase = get_supabase()
    result = supabase.table("classes").delete().eq("id", class_id).execute()
    return len(result.data) > 0 if result.data else False


def get_teacher_by_id(teacher_id: int) -> Optional[dict]:
    supabase = get_supabase()
    result = supabase.table("teachers").select("*").eq("id", teacher_id).execute()
    if result.data:
        return result.data[0]
    return None


def update_teacher(teacher_id: int, first_name: str, last_name: str, email: str, phone: str, class_id: Optional[int]) -> bool:
    supabase = get_supabase()
    supabase.table("teachers").update({
        "first_name": first_name.strip(),
        "last_name": last_name.strip(),
        "email": email.strip(),
        "phone": phone.strip(),
        "class_id": class_id
    }).eq("id", teacher_id).execute()
    return True


def delete_teacher(teacher_id: int) -> bool:
    supabase = get_supabase()
    result = supabase.table("teachers").delete().eq("id", teacher_id).execute()
    return len(result.data) > 0 if result.data else False


def get_student_by_id(student_id: int) -> Optional[dict]:
    supabase = get_supabase()
    result = supabase.table("students").select("*").eq("id", student_id).execute()
    if result.data:
        return result.data[0]
    return None


def update_student(student_id: int, first_name: str, last_name: str, tamil_name: str, class_id: int, status: str) -> bool:
    supabase = get_supabase()
    supabase.table("students").update({
        "first_name": first_name.strip(),
        "last_name": last_name.strip(),
        "tamil_name": tamil_name.strip(),
        "class_id": class_id,
        "status": status
    }).eq("id", student_id).execute()
    return True


def delete_student(student_id: int) -> bool:
    supabase = get_supabase()
    result = supabase.table("students").delete().eq("id", student_id).execute()
    return len(result.data) > 0 if result.data else False


def get_volunteer_by_id(volunteer_id: int) -> Optional[dict]:
    supabase = get_supabase()
    result = supabase.table("volunteers").select("*").eq("id", volunteer_id).execute()
    if result.data:
        return result.data[0]
    return None


def update_volunteer(volunteer_id: int, first_name: str, last_name: str, email: str, phone: str) -> bool:
    supabase = get_supabase()
    supabase.table("volunteers").update({
        "first_name": first_name.strip(),
        "last_name": last_name.strip(),
        "email": email.strip(),
        "phone": phone.strip()
    }).eq("id", volunteer_id).execute()
    return True


def delete_volunteer(volunteer_id: int) -> bool:
    supabase = get_supabase()
    result = supabase.table("volunteers").delete().eq("id", volunteer_id).execute()
    return len(result.data) > 0 if result.data else False


def get_user_by_id(user_id: int) -> Optional[dict]:
    supabase = get_supabase()
    result = supabase.table("users").select("*").eq("id", user_id).execute()
    if result.data:
        return result.data[0]
    return None


def update_user(user_id: int, username: str, role: str, teacher_id: Optional[int], password: Optional[str] = None) -> bool:
    try:
        supabase = get_supabase()
        update_data = {
            "username": username.strip().lower(),
            "role": role,
            "teacher_id": teacher_id
        }
        
        if password and password.strip():
            update_data["password_hash"] = hash_password(password)
        
        supabase.table("users").update(update_data).eq("id", user_id).execute()
        return True
    except APIError as e:
        if "duplicate" in str(e).lower() or "unique" in str(e).lower():
            return False
        raise
    except Exception as e:
        print(f"Error updating user: {e}")
        return False


def delete_user(user_id: int) -> bool:
    # Prevent deletion of the "admin" user
    user = get_user_by_id(user_id)
    if user and user.get("username", "").lower() == "admin":
        return False
    
    supabase = get_supabase()
    result = supabase.table("users").delete().eq("id", user_id).execute()
    return len(result.data) > 0 if result.data else False


ALLOWED_TABLE_RESETS = [
    "attendance",
    "students",
    "volunteers",
    "teachers",
    "classes",
    "users",
]


def truncate_table(table_name: str) -> None:
    name = table_name.strip().lower()
    if name not in ALLOWED_TABLE_RESETS:
        raise ValueError(f"Unsupported table: {table_name}")

    supabase = get_supabase()
    # Delete all rows from the table
    # Get all IDs first, then delete
    result = supabase.table(name).select("id").execute()
    if result.data:
        ids = [row["id"] for row in result.data]
        for id_val in ids:
            supabase.table(name).delete().eq("id", id_val).execute()

    if name == "users" and not get_user_by_username("admin"):
        add_user("admin", "admin123", role="admin")


def upsert_demo_data() -> None:
    """Optional helper when running locally."""
    supabase = get_supabase()
    result = supabase.table("classes").select("id").execute()
    
    if not result.data or len(result.data) == 0:
        supabase.table("classes").insert([
            {"name": "Kinder A", "description": "Beginners", "schedule": "Sundays 9am"},
            {"name": "Level 1", "description": "Intermediate", "schedule": "Sundays 10am"},
            {"name": "Adult Volunteers", "description": "Support", "schedule": "Sundays 9am"},
        ]).execute()


# Compatibility function for app.py - converts dict to Row-like object
class DictRow:
    """A dict-like object that behaves like sqlite3.Row for compatibility."""
    def __init__(self, data: dict):
        self._data = data
    
    def __getitem__(self, key):
        return self._data[key]
    
    def __getattr__(self, key):
        return self._data.get(key)
    
    def keys(self):
        return self._data.keys()
    
    def __iter__(self):
        return iter(self._data)
    
    def __len__(self):
        return len(self._data)
    
    def __contains__(self, key):
        return key in self._data
    
    def get(self, key, default=None):
        return self._data.get(key, default)
    
    def __dict__(self):
        return self._data


# Wrapper to maintain compatibility with existing code that expects Row objects
def _wrap_result(result: Any) -> Any:
    """Convert dict results to DictRow for compatibility."""
    if isinstance(result, dict):
        return DictRow(result)
    elif isinstance(result, list):
        return [DictRow(item) if isinstance(item, dict) else item for item in result]
    return result
