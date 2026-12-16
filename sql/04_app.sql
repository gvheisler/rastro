-- What the web app keeps about its own use: sessions, access events, every answer's
-- metrics and, only with the user's consent, the texts. Idempotent and never dropped by
-- the pipeline: unlike raw/staging/mart, this data cannot be rebuilt from the sources.
-- The model's SQL runs as the read-only role, which has no grant here.

create schema if not exists app;

create table if not exists app.sessions (
    id uuid primary key,
    username text not null,
    role text not null check (role in ('admin', 'guest')),
    ip text,
    user_agent text,
    -- null until the user answers the consent notice
    consent boolean,
    consent_at timestamptz,
    started_at timestamptz not null default now(),
    last_seen_at timestamptz not null default now(),
    ended_at timestamptz
);

-- Lets a reloaded page find its session again. Only a keyed hash of the browser's cookie.
alter table app.sessions add column if not exists token_hash text;
create index if not exists sessions_token on app.sessions (token_hash);

create table if not exists app.access_log (
    id bigint generated always as identity primary key,
    at timestamptz not null default now(),
    session_id uuid references app.sessions (id),
    username text,
    event text not null check (
        event in (
            'login_ok', 'login_fail', 'locked', 'logout', 'timeout', 'consent_yes', 'consent_no'
        )
    ),
    ip text,
    user_agent text
);
create index if not exists access_log_at on app.access_log (at);
create index if not exists access_log_failures on app.access_log (event, username, ip, at);

create table if not exists app.questions (
    id bigint generated always as identity primary key,
    asked_at timestamptz not null default now(),
    session_id uuid references app.sessions (id),
    username text,
    source text not null check (source in ('ui', 'cli', 'bench')),
    run_tag text,
    model_id text,
    provider text,
    model text not null,
    status text not null,
    latency_s numeric(10, 2) not null,
    steps integer not null,
    llm_calls integer not null,
    input_tokens integer not null,
    output_tokens integer not null,
    cached_tokens integer not null default 0,
    -- null when the model's price is unknown
    cost_usd numeric(12, 6),
    sql_errors integer not null default 0,
    guard_blocks integer not null default 0,
    filter_blocks integer not null default 0,
    result_rows integer not null default 0,
    truncated boolean not null default false,
    error text,
    question_chars integer not null,
    consent boolean not null,
    question text,
    answer text,
    sql text,
    -- texts only with consent, enforced by the database itself
    constraint questions_text_needs_consent check (
        consent or (question is null and answer is null and sql is null)
    )
);
create index if not exists questions_asked_at on app.questions (asked_at);
create index if not exists questions_user_day on app.questions (username, asked_at);
create index if not exists questions_model on app.questions (model_id);
create index if not exists questions_run_tag on app.questions (run_tag) where run_tag is not null;

create table if not exists app.llm_calls (
    question_id bigint not null references app.questions (id) on delete cascade,
    n integer not null,
    latency_s numeric(10, 3) not null,
    input_tokens integer not null,
    output_tokens integer not null,
    cached_tokens integer not null default 0,
    cost_usd numeric(12, 6),
    tool_calls integer not null default 0,
    error text,
    primary key (question_id, n)
);

create table if not exists app.feedback (
    question_id bigint primary key references app.questions (id) on delete cascade,
    -- 1 = thumbs up, 0 = thumbs down (st.feedback "thumbs")
    rating smallint not null check (rating in (0, 1)),
    comment text,
    at timestamptz not null default now()
);
