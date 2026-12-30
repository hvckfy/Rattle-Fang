# Static Fang extension example

This experimental source template is version 0.1.0, is maintained in the Fang repository and uses the repository's [Apache-2.0 license](../../../LICENSE). It is not a separately published or supported module. Follow the [contribution rules](../../../CONTRIBUTING.md) and report security concerns privately to the maintainer; never publish vulnerability details or credentials in an issue.

The library registers a single GET route at an explicit caller-supplied path and returns the ordinary registration result. It has no additional dependencies beyond Fang and Rattle, no background task, no network or filesystem access, and no global state. Omit the call to omit the route. Authorization is the caller's responsibility; this sample returns only a fixed public string.

See the [extension guide](../../../docs/PACKAGE_EXTENSIONS.md) for exact target/source pins, proof scope, consumer tests, limitations and migration policy. The template does not promise ABI or source compatibility with future Fang versions.
