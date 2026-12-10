Feature: An off-cluster deploy block, and the permissions a service declares on an auth client
  A service that runs off the cluster (a Cloudflare Pages site, say) has a
  deploy block without a namespace. It lists only needs that touch no cluster,
  such as auth.permissions, and nothing is implied: no namespace, rollout,
  Secrets or gate, and no workflow, overlay or units are looked at.
  auth.permissions declares roles on a client that already exists, as an
  auth.sign-in-client declares them on its own; pubdeploy checks the list and
  applies none of it.

  Background:
    Given the example service

  Scenario: An off-cluster block holds its permissions and nothing else
    Given the deploy block is {"needs": [{"type": "auth.permissions", "realm": "team", "client": "example.eu", "roles": [{"name": "example-corpus", "description": "Write the corpus"}, {"name": "example-review", "description": "Read drafts under review", "set": "docs-reviewers"}]}]}
    When I check the deploy block
    Then there is no problem
    And its needs are
      | need                         | implied by |
      | auth.permissions:example.eu |            |

  Scenario: The walk finds the declared permissions ready, for the access converger to apply
    Given the deploy block is {"needs": [{"type": "auth.permissions", "realm": "team", "client": "example.eu", "roles": [{"name": "example-corpus", "description": "Write the corpus"}, {"name": "example-review", "description": "Read drafts under review", "set": "docs-reviewers"}]}]}
    When I run pubdeploy "walk" "--offline"
    Then it succeeds
    And it prints "auth.permissions:example.eu"
    And it prints "2 permissions declared on the example.eu client of the realm team, for the access converger to apply"

  Scenario: sync --check passes an off-cluster block
    Given the deploy block is {"needs": [{"type": "auth.permissions", "realm": "team", "client": "example.eu", "roles": [{"name": "example-corpus", "description": "Write the corpus"}, {"name": "example-review", "description": "Read drafts under review", "set": "docs-reviewers"}]}]}
    When I run pubdeploy "sync-check" "--check"
    Then it succeeds

  Scenario: An off-cluster block may hold storage tenants, which touch no cluster
    Given the deploy block is {"needs": [{"type": "storage.tenant", "name": "example", "storage": "example-org/storage", "url": "https://storage.example.eu", "private": true, "read": ["github:example-org/example/.github/workflows/make-public.yml@refs/heads/main"]}, {"type": "storage.tenant", "name": "example-public", "storage": "example-org/storage", "url": "https://storage.example.eu", "private": false, "write": ["github:example-org/example/.github/workflows/make-public.yml@refs/heads/main"]}]}
    When I check the deploy block
    Then there is no problem
    And its needs are
      | need                          | implied by |
      | storage.tenant:example        |            |
      | storage.tenant:example-public |            |

  Scenario: A block with neither namespace nor needs is missing its namespace
    Given the deploy block is {}
    When I check the deploy block
    Then the only problem is "deploy: namespace is missing: the k3s namespace the service runs in"

  Scenario Outline: What an off-cluster block refuses is each one named phrase
    Given the deploy block is <block>
    When I check the deploy block
    Then the only problem is "<phrase>"

    Examples:
      | block                                                                                                                 | phrase                                                                                                                         |
      | {"host": "example.example.eu", "needs": [{"type": "auth.permissions", "realm": "team", "client": "example.eu", "roles": [{"name": "a"}]}]} | deploy: host is no setting of an off-cluster block (one without a namespace); it takes version, providers, executor and needs |
      | {"needs": [{"type": "upstream", "name": "files", "health": "https://files.example.eu/healthz"}]}                      | deploy: namespace is missing: the k3s namespace the service runs in |
      | {"needs": [{"type": "auth.permissions", "realm": "team", "client": "example.eu", "roles": [{"name": "a"}], "unit": "x"}]}    | deploy: needs[0]: an off-cluster block has no units                                                                             |
      | {"needs": [{"type": "auth.permissions", "realm": "team", "client": "A.eu", "roles": [{"name": "a"}]}]}                 | deploy: needs[0] (auth.permissions): client must be a client's id, in lower case, such as example.eu                          |
      | {"needs": [{"type": "auth.permissions", "realm": "team", "client": "example.eu", "roles": [{"name": "a", "set": "controller"}]}]} | deploy: needs[0] (auth.permissions): roles[0].set must not be controller: the controller is the access page's own, and never in a set |
      | {"needs": [{"type": "auth.permissions", "realm": "team", "client": "example.eu", "roles": [{"name": "a"}]}, {"type": "auth.permissions", "realm": "team", "client": "example.eu", "roles": [{"name": "b"}]}]} | deploy: needs[1]: auth.permissions:example.eu is declared twice |

  Scenario: A cluster service's block may hold permissions too
    Given the deploy block also needs {"type": "auth.permissions", "realm": "team", "client": "example.eu", "roles": [{"name": "example-review"}]}
    When I check the deploy block
    Then there is no problem
    And the plan has 1 "auth.permissions:example.eu"

  Scenario: A walk of an off-cluster block opens no channel to a cluster, offline or not
    Given the deploy block is {"needs": [{"type": "auth.permissions", "realm": "team", "client": "example.eu", "roles": [{"name": "example-corpus", "description": "Write the corpus"}]}]}
    When the walk's channels are chosen for the block, with --server "example-host" and --kubectl "kubectl --context example"
    Then the channel is "off-cluster", and kubectl and the server answer "no "

  Scenario: Given --server alone, an off-cluster block runs commands on the server and still reaches no cluster
    Given the deploy block is {"needs": [{"type": "auth.permissions", "realm": "team", "client": "example.eu", "roles": [{"name": "example-corpus", "description": "Write the corpus"}]}]}
    When the walk's channels are chosen for the block, with --server "example-host" and no --kubectl
    Then the channel is "off-cluster", with a connection to "example-host", and kubectl answers "no "

  Scenario Outline: SUSTENAUT_SERVER or the plane opens no server for an off-cluster block
    Given the deploy block is {"needs": [{"type": "auth.permissions", "realm": "team", "client": "example.eu", "roles": [{"name": "example-corpus", "description": "Write the corpus"}]}]}
    When the walk's channels are chosen for the block, with <server> and the environment <env>
    Then the channel is "off-cluster", and kubectl and the server answer "no "

    Examples:
      | server                  | env                                     |
      | no --server             | {"SUSTENAUT_SERVER": "example-host"}    |
      | --server "example-host" | {"PUBRULES_PLANE": "1"}                 |

  Scenario: An off-cluster block may name the namespace its fulfils run in, as the engine's Job
    Given the deploy block is {"executor": {"namespace": "auth"}, "needs": [{"type": "auth.permissions", "realm": "team", "client": "example.eu", "roles": [{"name": "example-corpus", "description": "Write the corpus"}]}]}
    When I check the deploy block
    Then there is no problem

  Scenario: A cluster service's block has no executor: its fulfils run in its own namespace
    Given the deploy block's "executor" is {"namespace": "auth"}
    When I check the deploy block
    Then the only problem is "deploy: executor is a setting of an off-cluster block only: a cluster service's fulfils run in its own namespace"

  Scenario: --unit "" names an off-cluster block's one unit, as the engine and its Job pass it
    Given the deploy block is {"needs": [{"type": "auth.permissions", "realm": "team", "client": "example.eu", "roles": [{"name": "example-corpus", "description": "Write the corpus"}]}]}
    When I run pubdeploy "walk" "--offline" "--unit="
    Then it succeeds
    And it prints "auth.permissions:example.eu"

  Scenario: The machine of an off-cluster block's unit, named ""
    Given the deploy block is {"needs": [{"type": "auth.permissions", "realm": "team", "client": "example.eu", "roles": [{"name": "example-corpus", "description": "Write the corpus"}]}]}
    When I run pubdeploy "machine" "--unit="
    Then it succeeds

  Scenario: A cluster block has no unit named ""
    When I run pubdeploy "walk" "--offline" "--unit="
    Then it fails
    And stderr mentions "--unit  is no unit of the deploy block"
