-- Project Nexus AI - PostgreSQL (Supabase) Schema

CREATE TABLE IF NOT EXISTS projects (
    id uuid PRIMARY KEY,
    name text NOT NULL,
    client_name text NOT NULL,
    description text NOT NULL DEFAULT '',
    business_objective text NOT NULL DEFAULT '',
    requirements jsonb NOT NULL DEFAULT '{}'::jsonb,
    status text NOT NULL CHECK (status IN ('Intake', 'Active', 'On Hold', 'Completed')),
    approval_status text NOT NULL CHECK (approval_status IN ('Pending', 'Approved', 'Rejected')),
    approval_reason text,
    approved_by_role text,
    approved_at timestamptz,
    start_date date,
    target_date date,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    CONSTRAINT projects_approval_invariant CHECK (status NOT IN ('Active', 'Completed') OR approval_status = 'Approved')
);

CREATE TABLE IF NOT EXISTS milestones (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name text NOT NULL,
    description text NOT NULL DEFAULT '',
    due_date date,
    status text NOT NULL CHECK (status IN ('Not Started', 'In Progress', 'At Risk', 'Done')),
    customer_visible boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    milestone_id uuid REFERENCES milestones(id) ON DELETE SET NULL,
    title text NOT NULL,
    description text NOT NULL DEFAULT '',
    workstream text NOT NULL DEFAULT '',
    owner_role text NOT NULL DEFAULT '',
    priority text NOT NULL CHECK (priority IN ('Critical', 'High', 'Medium', 'Low')),
    status text NOT NULL CHECK (status IN ('Backlog', 'To Do', 'In Progress', 'Blocked', 'In Review', 'Done')),
    progress integer NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
    estimated_effort double precision NOT NULL DEFAULT 0,
    effort_unit text NOT NULL DEFAULT 'hours',
    start_date date,
    due_date date,
    acceptance_criteria jsonb NOT NULL DEFAULT '[]'::jsonb,
    customer_visible boolean NOT NULL DEFAULT false,
    blocker_text text,
    blocker_at timestamptz,
    blocker_resolved_at timestamptz,
    sprint_name text,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS task_dependencies (
    id uuid PRIMARY KEY,
    task_id uuid NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    depends_on_task_id uuid NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    UNIQUE (task_id, depends_on_task_id),
    CHECK (task_id <> depends_on_task_id)
);

CREATE TABLE IF NOT EXISTS project_updates (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    author_role text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('update', 'internal_note', 'customer_message', 'customer_reply')),
    text text NOT NULL,
    visibility text NOT NULL CHECK (visibility IN ('customer', 'internal')),
    created_at timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS project_risks (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    task_id uuid REFERENCES tasks(id) ON DELETE CASCADE,
    milestone_id uuid REFERENCES milestones(id) ON DELETE CASCADE,
    title text NOT NULL,
    severity text NOT NULL CHECK (severity IN ('Critical', 'High', 'Medium', 'Low')),
    rule_code text NOT NULL,
    evidence text NOT NULL,
    mitigation text NOT NULL DEFAULT '',
    status text NOT NULL CHECK (status IN ('Open', 'Mitigating', 'Resolved')),
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS activity_logs (
    id uuid PRIMARY KEY,
    project_id text NOT NULL,
    actor_role text NOT NULL,
    action text NOT NULL,
    entity_type text NOT NULL,
    entity_id text NOT NULL,
    details jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL
);

-- Indexes on every FK + tasks(project_id, status)
CREATE INDEX IF NOT EXISTS idx_milestones_project_id ON milestones(project_id);
CREATE INDEX IF NOT EXISTS idx_tasks_project_id ON tasks(project_id);
CREATE INDEX IF NOT EXISTS idx_tasks_milestone_id ON tasks(milestone_id);
CREATE INDEX IF NOT EXISTS idx_tasks_project_status ON tasks(project_id, status);
CREATE INDEX IF NOT EXISTS idx_task_dependencies_task_id ON task_dependencies(task_id);
CREATE INDEX IF NOT EXISTS idx_task_dependencies_depends_on ON task_dependencies(depends_on_task_id);
CREATE INDEX IF NOT EXISTS idx_project_updates_project_id ON project_updates(project_id);
CREATE INDEX IF NOT EXISTS idx_project_risks_project_id ON project_risks(project_id);
CREATE INDEX IF NOT EXISTS idx_project_risks_task_id ON project_risks(task_id);
CREATE INDEX IF NOT EXISTS idx_project_risks_milestone_id ON project_risks(milestone_id);
CREATE INDEX IF NOT EXISTS idx_activity_logs_project_id ON activity_logs(project_id);

-- Enable RLS with no policies so anon keys can read/write nothing
ALTER TABLE projects ENABLE ROW LEVEL SECURITY;
ALTER TABLE milestones ENABLE ROW LEVEL SECURITY;
ALTER TABLE tasks ENABLE ROW LEVEL SECURITY;
ALTER TABLE task_dependencies ENABLE ROW LEVEL SECURITY;
ALTER TABLE project_updates ENABLE ROW LEVEL SECURITY;
ALTER TABLE project_risks ENABLE ROW LEVEL SECURITY;
ALTER TABLE activity_logs ENABLE ROW LEVEL SECURITY;
