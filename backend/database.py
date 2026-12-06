from supabase import create_client


SUPABASE_URL="https://jwektdrgxculmzpluvoy.supabase.co"
SUPABASE_KEY="sb_secret_bRLDb7pAZWh3I8clzzK1Jg_FRmJeA6v"

supabase = create_client(SUPABASE_URL, SUPABASE_KEY)
