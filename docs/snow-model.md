# Mt. Hood snow model

## Current snow depth estimate

The pipeline aligns daily [SNODAS snow depth and snow water equivalent](https://nsidc.org/data/g02158/versions/1) to a 30 m grid based on USGS 3DEP elevation data. It derives slope, aspect, and solar exposure from elevation and combines those layers with NLCD tree canopy. The [current model](../apps/pipeline/src/snow_melt_static/snow.py) applies bounded adjustments to estimate local differences in snow depth. The analysis grid is finer than the roughly 1 km SNODAS inputs.

## Forecast snow depth estimate

The [forecast pipeline](../apps/pipeline/src/snow_melt_static/forecast.py) starts from the current modeled depth and snow water equivalent. It aligns gridded temperature and quantitative precipitation from the National Weather Service’s National Digital Forecast Database (NDFD) to the model grid, adjusts temperature for elevation, and adds estimated snowfall or subtracts estimated melt at each step.

The [default forecast settings](../apps/pipeline/model_configs/snow-forecast-v0.json) use a temperature lapse rate of 6.5 °C/km, a 10:1 snow-to-liquid ratio, and a temperature-index melt coefficient of 3 mm of snow water equivalent per degree Celsius above freezing per day. The default interval is 12 hours, with a maximum horizon of seven days. The sequence ends when an interval lacks the required weather inputs. If those inputs are missing for the first future interval, the new sequence cannot be published. The model holds the baseline unchanged between the SNODAS valid time and the start of forecast weather.

These settings are configurable heuristics. The project has yet to validate its estimates as an operational local forecast or publish a backtest.
