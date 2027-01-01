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
    app_ref text NOT NULL,
    package text NOT NULL,
    UNIQUE (cim,app_ref,package)
);
CREATE INDEX variant_cim ON variant(cim);
CREATE TABLE product (
    version text REFERENCES catalog,
    id text REFERENCES variant,
    atc text NOT NULL,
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
    sms text REFERENCES substance,
    source jsonb NOT NULL,
    PRIMARY KEY (version,position),
    UNIQUE (version,position,sms)
);
CREATE INDEX names_sms ON sms_name(sms);
CREATE TABLE composition (
    version text,
    product text,
    position integer,
    sms text,
    name_position integer,
    PRIMARY KEY (version,product,position),
    UNIQUE (version,product,sms),
    FOREIGN KEY (version,product) REFERENCES product,
    FOREIGN KEY (version,name_position,sms) REFERENCES sms_name
);
CREATE INDEX composition_sms ON composition(sms);
CREATE TABLE fest_substance (
    version text REFERENCES catalog,
    id text,
    sms text,
    name_position integer,
    source jsonb NOT NULL,
    PRIMARY KEY (version,id),
    FOREIGN KEY (version,name_position,sms) REFERENCES sms_name
);
CREATE TABLE fest_strength (
    version text,
    id text,
    substance text,
    source jsonb NOT NULL,
    PRIMARY KEY (version,id),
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
    strength text NOT NULL,
    PRIMARY KEY (version,product,fest_product,position),
    FOREIGN KEY (version,product,position) REFERENCES composition,
    FOREIGN KEY (version,fest_product) REFERENCES fest_product,
    FOREIGN KEY (version,substance) REFERENCES fest_substance,
    FOREIGN KEY (version,strength) REFERENCES fest_strength
);
CREATE INDEX matching_fest ON matching(fest_product);
CREATE TABLE interaction (
    version text REFERENCES catalog,
    id text,
    status text NOT NULL,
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
CREATE TABLE member_hit (
    version text,
    rule text,
    group_position integer,
    member_position integer,
    product text,
    ingredient integer,
    PRIMARY KEY (version,rule,group_position,member_position,product,ingredient),
    FOREIGN KEY (version,rule,group_position,member_position) REFERENCES interaction_member,
    FOREIGN KEY (version,product,ingredient) REFERENCES composition
);
CREATE INDEX hit_product ON member_hit(version,product);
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
