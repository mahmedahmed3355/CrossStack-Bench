The service's `/metrics` page, made by the small library in `/app/metrics`, is rejected by the Prometheus
server, and the numbers on it do not add up. Make the library match `docs/SPEC.md`.

1. **Format.** Help texts and label values with quotes or line breaks break the page, infinite values are not
   written the way Prometheus reads them, the order of the metrics and of the labels is wrong, counters have
   the wrong sample names, and some invalid calls are accepted without complaint.
2. **Histogram.** The bucket counts are wrong and the page has no `+Inf` bucket.
3. **Threads.** Under load (try `python -m metrics.serve`), counters lose increments, a few label values
   show up with too small numbers, the page sometimes fails with an error, and histograms show sums and
   counts that do not belong together.

Keep the API of the document; the checks use it from other programs. Do not change `docs/`.
