import Link from "next/link";

export default function NotFound() {
  return (
    <div className="container page">
      <div className="card stack">
        <span className="eyebrow">404</span>
        <h1 className="page-title">Page not found</h1>
        <p className="lead">
          The page you requested does not exist. Try the national overview, the interactive map, or
          a location forecast.
        </p>
        <div className="row">
          <Link href="/" className="btn btn--primary">
            National overview
          </Link>
          <Link href="/maps" className="btn btn--secondary">
            Interactive maps
          </Link>
          <Link href="/forecast" className="btn btn--secondary">
            Location forecast
          </Link>
        </div>
      </div>
    </div>
  );
}
