VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    sequence INTEGER NOT NULL CHECK(sequence > 0),
    body TEXT NOT NULL,
    withdrawn INTEGER NOT NULL CHECK(withdrawn IN (0,1))
);
CREATE TABLE IF NOT EXISTS changes (
    change_no INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    body TEXT NOT NULL,
    withdrawn INTEGER NOT NULL,
    UNIQUE (document_id, sequence)
);
CREATE TABLE IF NOT EXISTS policies (
    revision INTEGER PRIMARY KEY AUTOINCREMENT,
    body TEXT NOT NULL,
    author TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS releases (
    generation INTEGER PRIMARY KEY AUTOINCREMENT,
    revision INTEGER NOT NULL REFERENCES policies(revision),
    parent INTEGER REFERENCES releases(generation),
    high_water INTEGER NOT NULL,
    checksum TEXT NOT NULL,
    reason TEXT NOT NULL,
    actor TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS release_documents (
    generation INTEGER NOT NULL REFERENCES releases(generation),
    document_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    body TEXT NOT NULL,
    PRIMARY KEY (generation, document_id)
);
CREATE TABLE IF NOT EXISTS postings (
    generation INTEGER NOT NULL REFERENCES releases(generation),
    term TEXT NOT NULL,
    document_id TEXT NOT NULL,
    frequency INTEGER NOT NULL,
    PRIMARY KEY (generation, term, document_id)
);
CREATE TABLE IF NOT EXISTS live (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    generation INTEGER NOT NULL REFERENCES releases(generation)
);
CREATE TABLE IF NOT EXISTS journal (
    event INTEGER PRIMARY KEY AUTOINCREMENT,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    generation INTEGER,
    details TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS requests (
    actor TEXT NOT NULL,
    key TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    response TEXT NOT NULL,
    PRIMARY KEY (actor, key)
);
CREATE TABLE IF NOT EXISTS impressions (
    id TEXT PRIMARY KEY,
    actor TEXT NOT NULL,
    generation INTEGER NOT NULL,
    ids TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS responses (
    impression TEXT NOT NULL REFERENCES impressions(id) ON DELETE CASCADE,
    item TEXT NOT NULL,
    event TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (impression, item, event)
);
CREATE INDEX IF NOT EXISTS changes_by_document ON changes(document_id, change_no DESC);
CREATE INDEX IF NOT EXISTS impression_actor ON impressions(actor, generation);
CREATE INDEX IF NOT EXISTS journal_generation ON journal(generation, event DESC);
CREATE TABLE IF NOT EXISTS bj_cases (
    case_no TEXT PRIMARY KEY,
    street TEXT NOT NULL,
    title TEXT NOT NULL,
    business_date TEXT NOT NULL,
    original_publication_minute INTEGER NOT NULL,
    morning_departure_minute INTEGER NOT NULL,
    opening_publication_minute INTEGER NOT NULL,
    evening_departure_minute INTEGER NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS bj_notices (
    notice_id TEXT PRIMARY KEY,
    case_no TEXT NOT NULL REFERENCES bj_cases(case_no),
    role TEXT NOT NULL CHECK(role IN ('original','new')),
    title TEXT NOT NULL,
    plate_codes TEXT NOT NULL,
    plate_labels TEXT NOT NULL,
    registered_seq INTEGER NOT NULL,
    change_no INTEGER,
    scheduled_publish_minute INTEGER,
    legacy_marked_published INTEGER NOT NULL DEFAULT 0 CHECK(legacy_marked_published IN (0,1)),
    mark_step INTEGER
);
CREATE TABLE IF NOT EXISTS bj_change_orders (
    order_no TEXT PRIMARY KEY,
    case_no TEXT NOT NULL REFERENCES bj_cases(case_no),
    street TEXT NOT NULL,
    title TEXT NOT NULL,
    total_new_notices INTEGER NOT NULL,
    legacy_marked_count INTEGER NOT NULL,
    status TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bj_change_items (
    item_no INTEGER PRIMARY KEY AUTOINCREMENT,
    order_no TEXT NOT NULL REFERENCES bj_change_orders(order_no),
    notice_id TEXT NOT NULL,
    step INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('supplement','restore_original')),
    change_no INTEGER,
    restore_key TEXT,
    legacy_marked_published INTEGER NOT NULL DEFAULT 0 CHECK(legacy_marked_published IN (0,1)),
    UNIQUE(order_no, notice_id, kind)
);
CREATE TABLE IF NOT EXISTS bj_delivery_orders (
    order_no TEXT NOT NULL REFERENCES bj_change_orders(order_no),
    shift TEXT NOT NULL CHECK(shift IN ('morning','evening')),
    shift_label TEXT NOT NULL,
    departure_minute INTEGER NOT NULL,
    as_of_generation INTEGER NOT NULL,
    plate_codes TEXT NOT NULL,
    plate_count INTEGER NOT NULL,
    manifest TEXT NOT NULL,
    request_key TEXT,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (order_no, shift)
);
CREATE TABLE IF NOT EXISTS bj_publications (
    generation INTEGER PRIMARY KEY REFERENCES releases(generation),
    case_no TEXT NOT NULL REFERENCES bj_cases(case_no),
    published_at_minute INTEGER NOT NULL,
    actor TEXT NOT NULL,
    notice_ids TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS bj_items_order_step ON bj_change_items(order_no, step, item_no);
CREATE INDEX IF NOT EXISTS bj_notices_case_seq ON bj_notices(case_no, registered_seq);
CREATE INDEX IF NOT EXISTS bj_delivery_order ON bj_delivery_orders(order_no);
CREATE INDEX IF NOT EXISTS bj_publications_time ON bj_publications(case_no, published_at_minute);
"""
