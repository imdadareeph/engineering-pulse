import Link from "next/link";

export default function HomePage() {
  return (
    <main>
      <p className="muted">Engineering Pulse · local</p>
      <h1>Overview</h1>
      <p>Change Radar and Drift read the local API with the session token on this machine.</p>
      <p>
        <Link href="/change-radar">Open Change Radar</Link>
        {" · "}
        <Link href="/drift">Open Drift</Link>
        {" · "}
        <Link href="/settings">Settings</Link>
      </p>
    </main>
  );
}