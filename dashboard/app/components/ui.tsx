import Link from "next/link";
import { findingChipClass } from "../lib/reports";

export function Filters({
  days,
  repository,
  findingType,
  types,
}: {
  days: string;
  repository: string;
  findingType: string;
  types: readonly string[];
}) {
  return (
    <form className="filters card card-static" method="get">
      <div className="field">
        <label htmlFor="days">Window</label>
        <select className="select" id="days" name="days" defaultValue={days}>
          <option value="7">7 days</option>
          <option value="30">30 days</option>
          <option value="90">90 days</option>
        </select>
      </div>
      <div className="field">
        <label htmlFor="repository">Repository</label>
        <input
          className="input"
          id="repository"
          name="repository"
          defaultValue={repository}
          placeholder="all repositories"
        />
      </div>
      <div className="field">
        <label htmlFor="finding_type">Finding type</label>
        <select className="select" id="finding_type" name="finding_type" defaultValue={findingType}>
          <option value="">all types</option>
          {types.map((type) => (
            <option key={type} value={type}>
              {type}
            </option>
          ))}
        </select>
      </div>
      <button className="btn btn-primary" type="submit">
        Apply filters
      </button>
    </form>
  );
}

export function EvidenceList({ uris }: { uris: string[] }) {
  if (uris.length === 0) {
    return <p className="muted">No evidence links in this view.</p>;
  }
  return (
    <div className="evidence-pills">
      {uris.map((uri) =>
        uri.startsWith("http://") || uri.startsWith("https://") ? (
          <a className="evidence-pill" href={uri} key={uri}>
            {uri}
          </a>
        ) : (
          <span className="evidence-pill" key={uri}>
            {uri}
          </span>
        ),
      )}
    </div>
  );
}

export function FindingChip({ type }: { type: string }) {
  return <span className={findingChipClass(type)}>{type}</span>;
}

export function StatusChip({
  kind,
  children,
}: {
  kind: "complete" | "active" | "new" | "locked" | "warning";
  children: string;
}) {
  return <span className={`chip chip-${kind}`}>{children}</span>;
}

export function PageHeader({
  eyebrow,
  title,
  subtitle,
}: {
  eyebrow: string;
  title: string;
  subtitle: string;
}) {
  return (
    <header className="section-head" style={{ alignItems: "start", flexDirection: "column" }}>
      <p className="muted">{eyebrow}</p>
      <h1 className="text-h1">{title}</h1>
      <p className="text-body-lg">{subtitle}</p>
    </header>
  );
}

export function TextLink({ href, children }: { href: string; children: string }) {
  return (
    <Link className="btn btn-ghost" href={href}>
      {children}
    </Link>
  );
}
