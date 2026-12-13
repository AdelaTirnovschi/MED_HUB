from collections import Counter

from .pipeline.orchestrator import ExtractionResult


def summary(result: ExtractionResult) -> str:

    lines = ["MedHub | Phase 1 extraction"]
    for batch in (result.anmdmr, result.ema, result.fest):
        stats = batch.diagnostics
        origin = batch.filename
        if batch.member:
            origin += f" / {batch.member}"
        if batch.versions:
            origin += f" ({', '.join(batch.versions)})"
        lines.extend((
            f"{batch.source}: {origin}",
            f"  read={stats.read}, accepted={stats.accepted}, rejected={len(stats.rejections)}",
        ))
        if stats.missing:
            lines.append("  Missing fields: " + ", ".join(
                f"{key}={value}" for key, value in sorted(stats.missing.items())
            ))
        lines.extend(f"  Rejected: {issue}" for issue in stats.rejections[:5])
        if len(stats.rejections) > 5:
            lines.append(f"  ... {len(stats.rejections) - 5} more rejections")

    meds, names, catalog = result.anmdmr.records, result.ema.records, result.fest.records
    lines.append(f"ANMDMR: {len({x.cim for x in meds})} distinct CIM")
    lines.append(f"EMA SMS: {len({x.sms_id for x in names})} distinct SMS IDs, "
                 f"{sum(x.preferred for x in names)} preferred names")
    for label, counts in (("domain", Counter(x.domain for x in names)),
                          ("status", Counter(x.status for x in names))):
        lines.append(f"  {label}: {dict(sorted(counts.items()))}")
    lines.append(f"FEST: {len(catalog.branded)} branded products, {len(catalog.generic)} generic products")
    ingredient_types = Counter(ref.kind for med in catalog.branded for ref in med.ingredients)
    lines.append(f"  branded ingredient references: {dict(sorted(ingredient_types.items()))}")
    lines.append(f"FEST: {len(catalog.substances)} substances, {len(catalog.strengths)} strengths")
    rules = catalog.interactions
    groups = sum(len(rule.groups) for rule in rules)
    members = sum(len(group.members) for rule in rules for group in rule.groups)
    atc = sum(m.atc is not None for r in rules for g in r.groups for m in g.members)
    lines.append(f"FEST: {len(rules)} interactions, {groups} groups, {members} members "
                 f"({atc} ATC, {members - atc} direct)")
    lines.append(f"  {sum(len(r.references) for r in rules)} references, "
                 f"{sum(len(r.display_rules) for r in rules)} display rules")
    lines.append(f"  relevance: {dict(sorted(Counter(r.relevance.value for r in rules).items()))}")
    lines.append(f"FEST: {len(catalog.not_evaluated)} not-evaluated entries")
    if result.complete:
        warnings = any(b.diagnostics.missing for b in (result.anmdmr, result.ema, result.fest))
        lines.append("Extraction completed with missing-field warnings." if warnings
                     else "Extraction completed.")
    else:
        lines.append("Extraction incomplete: rejected records.")
    return "\n".join(lines)
