# RepoLens Citation-Accuracy Benchmark Results

Pinned repositories: `requests` @ `v2.32.3` (`0e322af877`), `flask` @ `3.1.0` (`ab81496641`), `click` @ `8.1.8` (`934813e4d4`).

## Overall Comparison

| Retriever | Questions | File@1 | Span-Hit@1 | Exact-Span@1 | Mean IoU@1 | MRR | Recall@5 | Miss Rate | Citation Validity |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| BaselineChunkRetriever | 60 | 25.0% | 8.3% | 8.3% | 0.089 | 0.137 | 25.0% | 75.0% | 100.0% |
| EvidenceRetriever | 60 | 81.7% | 65.0% | 65.0% | 0.650 | 0.772 | 95.0% | 5.0% | 100.0% |

## Per-Repository Breakdown

| Repository | Retriever | N | File@1 | Span-Hit@1 | Exact-Span@1 | Mean IoU@1 | MRR | Recall@5 | Miss Rate | Validity |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `click` | BaselineChunkRetriever | 20 | 15.0% | 10.0% | 10.0% | 0.116 | 0.100 | 10.0% | 90.0% | 100.0% |
| `click` | EvidenceRetriever | 20 | 80.0% | 65.0% | 65.0% | 0.650 | 0.754 | 90.0% | 10.0% | 100.0% |
| `flask` | BaselineChunkRetriever | 20 | 35.0% | 10.0% | 10.0% | 0.100 | 0.178 | 35.0% | 65.0% | 100.0% |
| `flask` | EvidenceRetriever | 20 | 80.0% | 70.0% | 70.0% | 0.700 | 0.812 | 100.0% | 0.0% | 100.0% |
| `requests` | BaselineChunkRetriever | 20 | 25.0% | 5.0% | 5.0% | 0.050 | 0.133 | 30.0% | 70.0% | 100.0% |
| `requests` | EvidenceRetriever | 20 | 85.0% | 60.0% | 60.0% | 0.600 | 0.750 | 95.0% | 5.0% | 100.0% |

## Metric Definitions

- **File@1**: Top-1 prediction points to the exact ground-truth file.
- **Span-Hit@1**: Top-1 prediction matches the ground-truth file and line span (IoU >= 0.5, >= 80% GT coverage within 3x GT length, or clean >= 5-line sub-span inside GT).
- **Exact-Span@1**: Top-1 prediction matches the ground-truth file with start and end lines within +/- 2 lines.
- **Mean IoU@1**: Mean 1-based inclusive line-range IoU of the top-1 prediction (0.0 when file differs).
- **MRR**: Mean Reciprocal Rank of the first `span_match` in the ranked candidates.
- **Recall@5 / Miss Rate**: Fraction of questions with a `span_match` in the top 5 (`Miss Rate = 1 - Recall@5`).
- **Citation Validity**: Fraction of emitted citations whose file exists and whose `[line_start, line_end]` falls within the file's actual line count.

## Sample Failure Cases (EvidenceRetriever)

| ID | Repo | Type | Question | Expected | Top-1 Prediction |
| --- | --- | --- | --- | --- | --- |
| `click-04` | `click` | `miss_at_5` | How does a command group report an unknown subcommand after token normalization? | `src/click/core.py:1731-1756` (`MultiCommand.resolve_command`) | `src/click/core.py:269-439` (`Context.__init__`) |
| `click-05` | `click` | `miss_at_5` | Where does an option check the automatic environment variable prefix? | `src/click/core.py:2901-2918` (`Option.resolve_envvar_value`) | `src/click/utils.py:575-624` (`_expand_args`) |
| `req-20` | `requests` | `miss_at_5` | Where does the public GET helper default to allowing redirects? | `src/requests/api.py:62-73` (`get`) | `src/requests/api.py:88-100` (`head`) |
| `click-01` | `click` | `ranked_below_1` | How does closing a Click context release registered resources? | `src/click/core.py:599-606` (`Context.close`) | `src/click/core.py:587-597` (`Context.call_on_close`) |
| `click-03` | `click` | `ranked_below_1` | Where is a command callback invoked with parsed context parameters? | `src/click/core.py:1432-1443` (`Command.invoke`) | `src/click/decorators.py:546-551` (`HelpOption.show_help`) |
| `click-06` | `click` | `ranked_below_1` | Where are missing required parameters rejected after type conversion? | `src/click/core.py:2358-2367` (`Parameter.process_value`) | `src/click/types.py:89-94` (`ParamType.get_missing_message`) |
