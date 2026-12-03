from __future__ import annotations

import os

from argus.domain.store import AlphaStore
from argus.domain.supabase_gateway import SupabaseGateway
from argus.env import load_project_dotenv

load_project_dotenv()

PERSISTENCE_MODE = os.getenv("CUADRAO_PERSISTENCE_MODE", "memory").strip().lower()
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
store = AlphaStore()
supabase_gateway = SupabaseGateway.from_env() if PERSISTENCE_MODE == "supabase" else None

