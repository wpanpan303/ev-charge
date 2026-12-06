export default function ({ parentElement, data }) {
  const root = parentElement.querySelector(".kc");
  const view = root.kc ??= { chart: kitChart(root) };
  const title = root.querySelector('[data-f="title"]');
  if (data.title && title.textContent !== data.title) title.textContent = data.title;
  const legend = root.querySelector('[data-f="count"]');
  if (legend.textContent !== data.series.countUnit) legend.textContent = data.series.countUnit;
  view.chart.update(data.series);
}
