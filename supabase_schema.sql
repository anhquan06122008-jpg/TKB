-- =============================================================================
-- QLHT / EduMate 2.0 — Normalized Cloud PostgreSQL Schema & Row Level Security
-- Target: Supabase PostgreSQL (Compatible with SQLite v4 Schema in cloud_store.py)
-- Security: Every personal table enforces user_id ownership + PostgreSQL RLS.
-- =============================================================================

-- Enable pgcrypto for UUIDs if needed
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- 1. USERS & ACCOUNT SECURITY
CREATE TABLE IF NOT EXISTS public.users (
  id TEXT PRIMARY KEY,
  username TEXT UNIQUE NOT NULL,
  email TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL,
  salt TEXT NOT NULL,
  display_name TEXT NOT NULL,
  recovery_code_hash TEXT,
  recovery_code_salt TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. MULTI-DEVICE SESSIONS
CREATE TABLE IF NOT EXISTS public.sessions (
  token TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
  device_id TEXT DEFAULT '',
  device_name TEXT DEFAULT 'Trình duyệt Web',
  user_agent TEXT DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  expires_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON public.sessions(user_id);

-- 3. PASSWORD RESETS (Short-lived hashed tokens)
CREATE TABLE IF NOT EXISTS public.password_resets (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
  token_hash TEXT NOT NULL,
  expires_at TIMESTAMPTZ NOT NULL,
  used_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 4. COURSES (Môn học — dùng chung 1 nguồn dữ liệu qua course_id)
CREATE TABLE IF NOT EXISTS public.courses (
  user_id TEXT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
  id TEXT NOT NULL,
  course_id TEXT NOT NULL,
  name TEXT NOT NULL,
  code TEXT NOT NULL DEFAULT '',
  color TEXT NOT NULL DEFAULT '#2563eb',
  lecturer TEXT NOT NULL DEFAULT '',
  from_date TEXT,
  to_date TEXT,
  version INTEGER NOT NULL DEFAULT 1,
  field_versions_json TEXT NOT NULL DEFAULT '{}',
  last_device_id TEXT DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  deleted_at TIMESTAMPTZ,
  PRIMARY KEY (user_id, id)
);
CREATE INDEX IF NOT EXISTS idx_courses_user_updated ON public.courses(user_id, updated_at);

-- 5. SCHEDULE RULES (Quy tắc lịch lặp & ngoại lệ di chuyển/hủy từng buổi)
CREATE TABLE IF NOT EXISTS public.schedule_rules (
  user_id TEXT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
  id TEXT NOT NULL,
  course_id TEXT NOT NULL,
  wd INTEGER NOT NULL CHECK (wd BETWEEN 1 AND 7),
  slot INTEGER NOT NULL CHECK (slot BETWEEN 1 AND 8),
  room TEXT NOT NULL DEFAULT '',
  lecturer TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '',
  from_date TEXT,
  to_date TEXT,
  skip_json TEXT NOT NULL DEFAULT '[]',
  moved_json TEXT NOT NULL DEFAULT '{}',
  src TEXT DEFAULT '',
  detached_color TEXT DEFAULT '',
  detached_course_json TEXT,
  version INTEGER NOT NULL DEFAULT 1,
  field_versions_json TEXT NOT NULL DEFAULT '{}',
  last_device_id TEXT DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  deleted_at TIMESTAMPTZ,
  PRIMARY KEY (user_id, id)
);
CREATE INDEX IF NOT EXISTS idx_rules_user_updated ON public.schedule_rules(user_id, updated_at);

-- 6. TASKS & DEADLINES
CREATE TABLE IF NOT EXISTS public.tasks (
  user_id TEXT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
  id TEXT NOT NULL,
  title TEXT NOT NULL,
  course_id TEXT NOT NULL DEFAULT '',
  deadline TEXT,
  priority TEXT NOT NULL DEFAULT 'medium',
  completed BOOLEAN NOT NULL DEFAULT FALSE,
  reminder_offsets_json TEXT NOT NULL DEFAULT '[1440,60]',
  notes TEXT NOT NULL DEFAULT '',
  version INTEGER NOT NULL DEFAULT 1,
  field_versions_json TEXT NOT NULL DEFAULT '{}',
  last_device_id TEXT DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  deleted_at TIMESTAMPTZ,
  PRIMARY KEY (user_id, id)
);
CREATE INDEX IF NOT EXISTS idx_tasks_user_updated ON public.tasks(user_id, updated_at);

-- 7. EXAMS
CREATE TABLE IF NOT EXISTS public.exams (
  user_id TEXT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
  id TEXT NOT NULL,
  subject_name TEXT NOT NULL,
  course_id TEXT NOT NULL DEFAULT '',
  exam_date TEXT NOT NULL,
  exam_time TEXT NOT NULL,
  duration_min INTEGER NOT NULL DEFAULT 90,
  room TEXT NOT NULL DEFAULT '',
  seat TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '',
  reminder_offsets_json TEXT NOT NULL DEFAULT '[1440,120,30]',
  version INTEGER NOT NULL DEFAULT 1,
  field_versions_json TEXT NOT NULL DEFAULT '{}',
  last_device_id TEXT DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  deleted_at TIMESTAMPTZ,
  PRIMARY KEY (user_id, id)
);
CREATE INDEX IF NOT EXISTS idx_exams_user_updated ON public.exams(user_id, updated_at);

-- 8. USER SETTINGS (Theme Dark/Light/Auto + Notification Settings + Academic Meta)
CREATE TABLE IF NOT EXISTS public.user_settings (
  user_id TEXT PRIMARY KEY REFERENCES public.users(id) ON DELETE CASCADE,
  settings_json TEXT NOT NULL DEFAULT '{}',
  version INTEGER NOT NULL DEFAULT 1,
  field_versions_json TEXT NOT NULL DEFAULT '{}',
  last_device_id TEXT DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 9. AUDIT LOGS (Lịch sử chỉnh sửa phân quyền theo tài khoản)
CREATE TABLE IF NOT EXISTS public.audit_logs (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
  device_id TEXT DEFAULT '',
  device_name TEXT DEFAULT '',
  entity_type TEXT NOT NULL,
  entity_id TEXT NOT NULL,
  action TEXT NOT NULL,
  summary TEXT NOT NULL,
  before_json TEXT,
  after_json TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_audit_user_created ON public.audit_logs(user_id, created_at DESC);

-- 10. SERVER BACKUPS (Sao lưu có lịch sử & khôi phục an toàn)
CREATE TABLE IF NOT EXISTS public.user_backups (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
  label TEXT NOT NULL,
  trigger_type TEXT NOT NULL DEFAULT 'manual',
  data_json TEXT NOT NULL,
  counts_json TEXT NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_backups_user_created ON public.user_backups(user_id, created_at DESC);

-- 11. OFFLINE IDEMPOTENCY LOG (Tránh tạo trùng bản ghi khi đồng bộ lại từ hàng đợi)
CREATE TABLE IF NOT EXISTS public.sync_ops (
  user_id TEXT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
  op_id TEXT NOT NULL,
  entity_type TEXT NOT NULL,
  entity_id TEXT NOT NULL,
  result_json TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (user_id, op_id)
);

-- 12. WEB PUSH SUBSCRIPTIONS (Nhận thông báo khi đóng trình duyệt qua Backend Scheduler)
CREATE TABLE IF NOT EXISTS public.push_subscriptions (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
  device_id TEXT NOT NULL,
  endpoint TEXT NOT NULL,
  p256dh TEXT NOT NULL DEFAULT '',
  auth_secret TEXT NOT NULL DEFAULT '',
  user_agent TEXT DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_push_user_id ON public.push_subscriptions(user_id);

-- 13. LEGACY SNAPSHOT COMPATIBILITY TABLE (Duy trì tương thích ngược & rollback)
CREATE TABLE IF NOT EXISTS public.schedules (
  user_id TEXT PRIMARY KEY REFERENCES public.users(id) ON DELETE CASCADE,
  data_json TEXT NOT NULL,
  version INTEGER NOT NULL DEFAULT 1,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  migrated_v4_at TIMESTAMPTZ
);

-- =============================================================================
-- ROW LEVEL SECURITY (RLS) POLICIES FOR SUPABASE / DIRECT CLIENT ACCESS PROTECTION
-- Note: Backend service_role bypasses RLS intentionally only after verifying
-- Bearer session user_id on server; anon/authenticated roles are strictly locked.
-- =============================================================================
ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.password_resets ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.courses ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.schedule_rules ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.tasks ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.exams ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.user_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.audit_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.user_backups ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.sync_ops ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.push_subscriptions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.schedules ENABLE ROW LEVEL SECURITY;

-- Policy helper when using Supabase Auth JWT directly (auth.uid()::text = user_id):
DROP POLICY IF EXISTS courses_owner_policy ON public.courses;
CREATE POLICY courses_owner_policy ON public.courses
  USING (auth.uid()::text = user_id) WITH CHECK (auth.uid()::text = user_id);

DROP POLICY IF EXISTS rules_owner_policy ON public.schedule_rules;
CREATE POLICY rules_owner_policy ON public.schedule_rules
  USING (auth.uid()::text = user_id) WITH CHECK (auth.uid()::text = user_id);

DROP POLICY IF EXISTS tasks_owner_policy ON public.tasks;
CREATE POLICY tasks_owner_policy ON public.tasks
  USING (auth.uid()::text = user_id) WITH CHECK (auth.uid()::text = user_id);

DROP POLICY IF EXISTS exams_owner_policy ON public.exams;
CREATE POLICY exams_owner_policy ON public.exams
  USING (auth.uid()::text = user_id) WITH CHECK (auth.uid()::text = user_id);

DROP POLICY IF EXISTS settings_owner_policy ON public.user_settings;
CREATE POLICY settings_owner_policy ON public.user_settings
  USING (auth.uid()::text = user_id) WITH CHECK (auth.uid()::text = user_id);

DROP POLICY IF EXISTS audit_owner_policy ON public.audit_logs;
CREATE POLICY audit_owner_policy ON public.audit_logs
  FOR SELECT USING (auth.uid()::text = user_id);

DROP POLICY IF EXISTS backups_owner_policy ON public.user_backups;
CREATE POLICY backups_owner_policy ON public.user_backups
  USING (auth.uid()::text = user_id) WITH CHECK (auth.uid()::text = user_id);

DROP POLICY IF EXISTS push_owner_policy ON public.push_subscriptions;
CREATE POLICY push_owner_policy ON public.push_subscriptions
  USING (auth.uid()::text = user_id) WITH CHECK (auth.uid()::text = user_id);

-- Realtime publication (enable for Supabase Realtime if client subscribes directly later)
-- ALTER PUBLICATION supabase_realtime ADD TABLE public.courses, public.schedule_rules, public.tasks, public.exams, public.user_settings;
