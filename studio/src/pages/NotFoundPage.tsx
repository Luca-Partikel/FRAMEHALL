import { Link } from "react-router";

export function NotFoundPage() {
  return (
    <main className="grid min-h-dvh place-items-center bg-neutral-950 p-8 text-neutral-100">
      <div className="text-center">
        <h1 className="text-2xl font-semibold">Page not found</h1>
        <p className="mt-2 text-neutral-400">This address does not exist in FRAMEHALL Studio.</p>
        <Link className="mt-6 inline-block underline underline-offset-4" to="/">
          Go to the start page
        </Link>
      </div>
    </main>
  );
}
