# Mt. Hood snow model

## Current snow depth estimate

The pipeline aligns daily [SNODAS snow depth and snow water equivalent](https://nsidc.org/data/g02158/versions/1) to a 30 m grid based on USGS 3DEP elevation data. It derives slope, aspect, and solar exposure from elevation and combines those layers with NLCD tree canopy. The [current model](../apps/pipeline/src/snow_melt_static/snow.py) applies bounded adjustments to estimate local differences in snow depth. The analysis grid is finer than the roughly 1 km SNODAS inputs.

## Forecast snow depth estimate

The [forecast pipeline](../apps/pipeline/src/snow_melt_static/forecast.py) starts from the current modeled depth and snow water equivalent. It aligns gridded temperature and quantitative precipitation from the National Weather Service’s National Digital Forecast Database (NDFD) to the model grid, adjusts temperature for elevation, and adds estimated snowfall or subtracts estimated melt at each step.

The [default forecast settings](../apps/pipeline/model_configs/snow-forecast-v0.json) use a temperature lapse rate of 6.5 °C/km, a 10:1 snow-to-liquid ratio, and a temperature-index melt coefficient of 3 mm of snow water equivalent per degree Celsius above freezing per day. The default interval is 12 hours, with a maximum horizon of seven days. Every refresh recomputes from the SNODAS valid time. Hourly RTMA temperature and MRMS Pass 2 precipitation advance the estimate where both cover the model grid; saved NDFD forecasts fill elapsed gaps. A fresh NDFD forecast supplies future weather. Precipitation is apportioned when weather periods are split. If an elapsed interval cannot be covered, the previous publication remains in place and the job reports the missing interval. Forecast inputs are also saved on an unsuccessful bootstrap attempt so later runs can bridge recent analysis delays.

These settings are configurable heuristics. The project has yet to validate its estimates as an operational local forecast or publish a backtest.
