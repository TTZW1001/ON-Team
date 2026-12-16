P5 bounded public-method negotiation adapts stonesver/otonote commit
6140b80cb515c518a754b29ee79ae90400113bb5 (MIT).
The gated authentication bridge includes its growth_login, global_game_config,
game_service_status and growth_export Python modules under the same MIT license.
Offline threshold projection/decoding is adapted from ournotes-growth-exporter
v0.1.0-alpha.3, commit 1c423fcd0d9cc67227a3f08b665290cdad8fa169 (MIT).

On 2026-10-28, the four authentication/decoding modules were compared against
ournotes-growth-exporter v0.2.0-alpha.2, commit
ea8a6f3df7935c78f0e6e409855547cae1b1425d. Source text matches after newline
normalization. The local 1.1.0 adapter additionally binds authentication to the
validated local data version and still requires explicit reconciliation.

Copyright (c) 2026 OtoNote contributors
Copyright (c) 2026 Our Notes tool contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies
of the Software, and to permit persons to whom the Software is furnished to do
so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

No SDK configuration is included. The independently obtained local exporter
runtime is checksum-checked. The desktop personal-use integration can invoke
the isolated bridge for a single user-initiated account read. Offline QA does
not authenticate or read SDK configuration. This does not establish official
game API authorization or a right to redistribute third-party configuration.
