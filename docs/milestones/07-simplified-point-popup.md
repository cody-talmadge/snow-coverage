# 07 · Simplified point popup

The public map popup leads with estimated depth in inches, elevation in feet, and the selected frame's valid time in Pacific time. Forecast selections query the forecast point endpoint with the clicked latitude/longitude and selected frame index. Current and held SNODAS frames use current point inspection. Zero depth is shown as `0 in · no snow`; raster nodata is shown as unavailable; an out-of-coverage response is explained separately. Loading and request failures have distinct messages. The panel fits narrow viewports, scrolls when needed, focuses its close control when opened, and dismisses with Escape.

Probability, class, baseline depth, SWE, and terrain diagnostics remain under a collapsed Developer diagnostics disclosure. The API continues to return the detailed values for developers.

## Reporting integration gap

This checkout has no public in-app reporting form, route, or backend endpoint. The popup therefore does not show a Report conditions here button. When the reporting flow is added, connect it to the selected pin and pass its latitude and longitude; for a forecast frame, also consider passing the displayed valid time. Until then, users can send public feedback through the GitHub issues link on the About page.

No behavior from launch-table item 06 is integrated by this change because that launch table is not present in this repository checkout. Recheck item 06 when the launch table is available and connect any reporting capability there before exposing the action.
