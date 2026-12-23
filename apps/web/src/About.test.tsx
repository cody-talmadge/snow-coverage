import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

vi.mock("./components/MapView", () => ({ MapView: () => null }));
vi.mock("./components/AdminConsole", () => ({ AdminConsole: () => null }));

describe("About navigation", () => {
  afterEach(() => { cleanup(); window.history.replaceState(null, "", "/"); });

  it("renders a direct About URL and preserves map location in navigation links", () => {
    window.history.replaceState(null, "", "/about?example=1#10/45.3735/-121.6959");
    render(<App />);
    expect(screen.getByRole("heading", { name: "About Winter Terrain" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Map" })).toHaveAttribute("href", "/?example=1#10/45.3735/-121.6959");
    expect(screen.getByRole("link", { name: "About" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: "GitHub issues" })).toHaveAttribute("href", "https://github.com/cody-talmadge/snow-coverage/issues");
    expect(screen.getByRole("heading", { name: "How do I report conditions?" })).toBeInTheDocument();
    expect(screen.getByText(/Reports are private to the site owner/)).toBeInTheDocument();
    expect(screen.queryByText(/does not currently provide an in-app feedback or reporting form/)).not.toBeInTheDocument();
  });

  it("supports the trailing-slash URL and keyboard focus", () => {
    window.history.replaceState(null, "", "/about/#9/45/-122");
    render(<App />);
    const link = screen.getByRole("link", { name: "Map" });
    link.focus();
    expect(link).toHaveFocus();
    expect(link).toHaveAttribute("href", "/#9/45/-122");
  });
});
