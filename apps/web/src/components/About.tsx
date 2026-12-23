import { DEFAULT_REGION } from "../lib/region";

const repo = "https://github.com/cody-talmadge/snow-coverage";
const isPnw = DEFAULT_REGION === "pnw";

export function About() {
  const mapUrlSuffix = window.location.search + window.location.hash;
  return <main className="about-page">
    <header className="site-nav about-site-nav">
      <a className="site-brand" href={`/${mapUrlSuffix}`} aria-label="Winter Terrain map">
        <img src="/favicon.svg" alt="" width="40" height="40" />
        <span>Winter Terrain</span>
      </a>
      <nav className="site-nav-links" aria-label="Main navigation">
        <a className="site-nav-link" href={`/${mapUrlSuffix}`}>Map</a>
        <a className="site-nav-link is-current" href={`/about${mapUrlSuffix}`} aria-current="page">About</a>
      </nav>
    </header>
    <div className="about-content">
      <p className="about-eyebrow">{isPnw ? "Pacific Northwest · Oregon, Washington, and Idaho" : "Mt. Hood · Oregon"}</p>
      <h1>About Winter Terrain</h1>
      <p className="about-lead">Winter Terrain is an experimental way to explore where snow may be lingering or changing. {isPnw ? "The current region covers Oregon, Washington, and Idaho on a 300 m grid." : "The current pilot covers Mt. Hood, Oregon."}</p>
      <section>
        <h2>Why this map?</h2>
        <p>I built this map to help plan Nordic skiing and gravel rides, and to explore hiking routes as snow melts. The colors show estimated total snow depth, not a field measurement or a guarantee that a route is passable.</p>
      </section>
      <section>
        <h2>Where does the snow estimate come from?</h2>
        <p>Daily <a href="https://nsidc.org/data/g02158/versions/1">SNODAS</a> snow depth and snow water equivalent data start at roughly 1 km resolution. The model uses <a href="https://www.usgs.gov/3d-elevation-program">USGS 3DEP</a> elevation and <a href="https://www.mrlc.gov/">NLCD</a> tree canopy to adjust the estimate for terrain on a {isPnw ? "300 m" : "30 m"} grid. That finer grid does not mean snow was measured at every grid cell.</p>
        <p>Forecast frames use <a href="https://www.weather.gov/mdl/ndfd_home">National Weather Service NDFD</a> temperature and precipitation to estimate snowfall and melt. Basemap attribution appears on the map.</p>
      </section>
      <section>
        <h2>How fresh are the frames?</h2>
        <p>The system attempts a daily update, with retries when new data is not ready. A failed or missing update can leave an older publication in place. Check the times on the map; old frames may no longer represent current conditions.</p>
        <p>The default forecast uses 12-hour intervals and reaches up to seven days only when the needed weather data is available. It may be shorter or unavailable. The initial snow estimate is held unchanged until forecast weather begins.</p>
      </section>
      <section>
        <h2>Can I rely on a clear road or trail?</h2>
        <p>No. These estimates have not been validated as a local forecast. Snow can vary within a grid cell, and the model does not account for plowing, grooming, closures, road maintenance, or all local conditions. It is not avalanche, road safety, or route guidance. Check current conditions and official road, trail, weather, and avalanche information before going.</p>
        <p>{isPnw ? "Coverage is limited to Oregon, Washington, and Idaho; a transparent or missing layer does not establish that a place is snow-free." : "Coverage is limited to the Mt. Hood pilot area; a transparent or missing layer does not establish that a place is snow-free."}</p>
      </section>
      <section>
        <h2>How do I report conditions?</h2>
        <p>Choose “Report conditions” on the map and select the place where you saw the snow. You can also click a map point, inspect its estimate, and choose “Report conditions.” Adjust the pin or choose “Use my location” if you want the browser to request your device location. You can report a place different from your current location.</p>
        <p>Enter when you observed the conditions in your device’s local time, then choose the snow coverage. Depth, surface type, and notes are optional. Reports are private to the site owner and used to evaluate the snow model; they are not shown as public map markers. We store the location you report and the condition details, but don’t ask for your name or email. Device location is requested only when you choose “Use my location.”</p>
      </section>
      <section>
        <h2>Feedback and project details</h2>
        <p>Share feedback or report an issue through <a href={`${repo}/issues`}>GitHub issues</a>, or visit the <a href={repo}>project repository</a> for the model notes and source code. Issues are public, so avoid posting private information.</p>
        <p>The map can request your device location when you choose “Locate me.” Map and inspection requests reach the services used to provide them. Condition reports are handled separately from public GitHub issues.</p>
      </section>
    </div>
  </main>;
}
