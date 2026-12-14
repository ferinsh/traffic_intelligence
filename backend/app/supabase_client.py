import os
from pathlib import Path

from dotenv import load_dotenv
from supabase import create_client, Client

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_SECRET_KEY = os.getenv("SUPABASE_SECRET_KEY")
SUPABASE_PUBLISHABLE_KEY = os.getenv("SUPABASE_PUBLISHABLE_KEY")

if not SUPABASE_URL or not SUPABASE_SECRET_KEY:
    raise ValueError("Missing Supabase credentials")

# Backend database client
supabase: Client = create_client(
    SUPABASE_URL,
    SUPABASE_SECRET_KEY
)

# User authentication client
auth_client: Client = create_client(
    SUPABASE_URL,
    SUPABASE_PUBLISHABLE_KEY
)