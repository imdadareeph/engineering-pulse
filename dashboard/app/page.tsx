import Link from "next/link";

export default function HomePage() {
  return (
    <main>
      <p className="muted">Engineering Pulse · local</p>
      <h1>Overview</h1>
      <p>Milestone 1 serves Change Radar. The other modules are not wired up yet.</p>
      <p>
        <Link href="/change-radar">Open Change Radar</Link>
      </p>
    </main>
  );
}
