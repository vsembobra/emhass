import { use } from 'echarts/core';
import { LineChart, BarChart, CustomChart } from 'echarts/charts';
import {
  GridComponent,
  LegendComponent,
  LegendScrollComponent,
  TooltipComponent,
  MarkPointComponent,
  MarkLineComponent,
  MarkAreaComponent,
  DataZoomInsideComponent,
  GraphicComponent,
} from 'echarts/components';
import { CanvasRenderer, SVGRenderer } from 'echarts/renderers';

use([
  LineChart,
  BarChart,
  CustomChart,
  CanvasRenderer,
  SVGRenderer,
  GridComponent,
  LegendComponent,
  LegendScrollComponent,
  TooltipComponent,
  MarkPointComponent,
  MarkLineComponent,
  MarkAreaComponent,
  DataZoomInsideComponent,
  GraphicComponent,
]);
export { init, getInstanceByDom, graphic, version, dispose } from 'echarts/core';
