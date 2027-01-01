BEGIN;

CREATE TABLE catalog (
    version text PRIMARY KEY,
    contract text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL DEFAULT 'candidate' CHECK (status IN ('candidate','published')),
    clinical_review text NOT NULL DEFAULT 'pending' CHECK (clinical_review IN ('pending','approved')),
    CHECK (status <> 'published' OR clinical_review = 'approved')
);

CREATE UNIQUE INDEX one_published ON catalog(status) WHERE status = 'published';

CREATE TABLE source_version (
    version text REFERENCES catalog,
    source text,
    filename text NOT NULL,
    digest text NOT NULL,
    declared jsonb NOT NULL,
    PRIMARY KEY (version,source)
);

CREATE TABLE etl_run (
    id uuid PRIMARY KEY,
    status text NOT NULL CHECK (status IN ('running','succeeded','failed')),
    stage text NOT NULL,
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    version text REFERENCES catalog,
    report jsonb NOT NULL DEFAULT '{}',
    error text,
    CHECK ((status = 'running') = (finished_at IS NULL))
);

CREATE TABLE variant (
    id text PRIMARY KEY,
    cim text NOT NULL,
    app_ref text,
    UNIQUE NULLS NOT DISTINCT (cim,app_ref)
);

CREATE INDEX variant_cim ON variant(cim);

CREATE TABLE product (
    version text REFERENCES catalog,
    id text REFERENCES variant,
    atc text,
    atc_status text NOT NULL CHECK (atc_status IN ('confirmed','unknown','different')),
    source jsonb NOT NULL,
    positions integer[] NOT NULL,
    evidence jsonb NOT NULL,
    PRIMARY KEY (version,id)
);

CREATE INDEX product_atc ON product(version,atc);

CREATE TABLE substance (
    sms text PRIMARY KEY
);

CREATE TABLE sms_name (
    version text REFERENCES catalog,
    position integer,
    sms text NOT NULL REFERENCES substance,
    source jsonb NOT NULL,
    PRIMARY KEY (version,position),
    UNIQUE (version,position,sms)
);

CREATE INDEX names_sms ON sms_name(sms);

CREATE TABLE composition (
    version text,
    product text,
    position integer,
    sms text NOT NULL,
    name_position integer NOT NULL,
    PRIMARY KEY (version,product,position),
    UNIQUE (version,product,sms),
    UNIQUE (version,product,position,sms),
    FOREIGN KEY (version,product) REFERENCES product,
    FOREIGN KEY (version,name_position,sms) REFERENCES sms_name(version,position,sms)
);

CREATE INDEX composition_sms ON composition(sms);

CREATE TABLE fest_substance (
    version text REFERENCES catalog,
    id text,
    sms text NOT NULL,
    name_position integer NOT NULL,
    source jsonb NOT NULL,
    PRIMARY KEY (version,id),
    UNIQUE (version,id,sms),
    FOREIGN KEY (version,name_position,sms) REFERENCES sms_name(version,position,sms)
);

CREATE TABLE fest_strength (
    version text,
    id text,
    substance text NOT NULL,
    source jsonb NOT NULL,
    PRIMARY KEY (version,id),
    UNIQUE (version,id,substance),
    FOREIGN KEY (version,substance) REFERENCES fest_substance
);

CREATE TABLE fest_product (
    version text REFERENCES catalog,
    id text,
    source jsonb NOT NULL,
    PRIMARY KEY (version,id)
);

CREATE TABLE matching (
    version text,
    product text,
    fest_product text,
    position integer,
    substance text NOT NULL,
    strength text,
    sms text NOT NULL,
    dose_status text NOT NULL CHECK (dose_status IN ('equal','different','unknown')),
    PRIMARY KEY (version,product,fest_product,position),
    FOREIGN KEY (version,product,position,sms) REFERENCES composition(version,product,position,sms),
    FOREIGN KEY (version,fest_product) REFERENCES fest_product,
    FOREIGN KEY (version,substance,sms) REFERENCES fest_substance(version,id,sms),
    FOREIGN KEY (version,strength,substance) REFERENCES fest_strength(version,id,substance)
);

CREATE INDEX matching_fest ON matching(fest_product);

CREATE TABLE interaction (
    version text REFERENCES catalog,
    id text,
    status text NOT NULL,
    context text NOT NULL,
    source jsonb NOT NULL,
    PRIMARY KEY (version,id)
);

CREATE TABLE interaction_group (
    version text,
    rule text,
    position integer CHECK (position IN (0,1)),
    name text,
    PRIMARY KEY (version,rule,position),
    FOREIGN KEY (version,rule) REFERENCES interaction
);

CREATE TABLE interaction_member (
    version text,
    rule text,
    group_position integer,
    position integer,
    name text NOT NULL,
    atc text,
    substance_ref text,
    code jsonb,
    resolved boolean NOT NULL,
    CHECK ((atc IS NULL) <> (substance_ref IS NULL)),
    PRIMARY KEY (version,rule,group_position,position),
    FOREIGN KEY (version,rule,group_position) REFERENCES interaction_group
);

CREATE INDEX member_atc ON interaction_member(version,atc);
CREATE INDEX member_substance ON interaction_member(version,substance_ref);

CREATE TABLE atc_hit (
    version text,
    selector text,
    product text,
    PRIMARY KEY (version,selector,product),
    FOREIGN KEY (version,product) REFERENCES product
);

CREATE INDEX hit_product ON atc_hit(version,product);

CREATE VIEW member_hit AS
SELECT m.version,m.rule,m.group_position,m.position AS member_position,h.product,
       NULL::integer AS ingredient, 'atc' AS scope
FROM interaction_member m JOIN atc_hit h ON h.version=m.version AND h.selector=m.atc
WHERE m.resolved
UNION ALL
SELECT m.version,m.rule,m.group_position,m.position,c.product,c.position,'direct'
FROM interaction_member m
JOIN fest_substance s ON s.version=m.version AND s.id=m.substance_ref
JOIN composition c ON c.version=s.version AND c.sms=s.sms
WHERE m.resolved;

CREATE TABLE bibliography (
    version text,
    rule text,
    position integer,
    source text NOT NULL,
    link text,
    PRIMARY KEY (version,rule,position),
    FOREIGN KEY (version,rule) REFERENCES interaction
);

CREATE TABLE display_rule (
    version text,
    rule text,
    position integer,
    code jsonb NOT NULL,
    PRIMARY KEY (version,rule,position),
    FOREIGN KEY (version,rule) REFERENCES interaction
);

CREATE TABLE not_evaluated (
    version text REFERENCES catalog,
    wrapper text,
    atc text NOT NULL,
    source jsonb NOT NULL,
    PRIMARY KEY (version,wrapper)
);

CREATE TABLE original_text (
    digest text PRIMARY KEY,
    contract text NOT NULL,
    original text NOT NULL
);

CREATE TABLE rule_text (
    version text,
    rule text,
    field text,
    digest text REFERENCES original_text,
    PRIMARY KEY (version,rule,field),
    FOREIGN KEY (version,rule) REFERENCES interaction
);

CREATE TABLE translation (
    digest text REFERENCES original_text,
    revision text,
    status text NOT NULL CHECK (status IN ('absent','failed','automatic','structural_issues','approved','rejected')),
    translated text,
    flags jsonb NOT NULL,
    reviewer text,
    reviewed_at timestamptz,
    reviewed_version text,
    CHECK ((status IN ('absent','failed')) = (translated IS NULL)),
    CHECK (status NOT IN ('approved','rejected') OR
        (reviewer IS NOT NULL AND reviewed_at IS NOT NULL AND reviewed_version IS NOT NULL AND reviewed_version = digest)),
    PRIMARY KEY (digest,revision)
);

CREATE TABLE run_translation (
    run uuid REFERENCES etl_run,
    digest text,
    revision text,
    PRIMARY KEY (run,digest),
    FOREIGN KEY (digest,revision) REFERENCES translation
);

COMMIT;