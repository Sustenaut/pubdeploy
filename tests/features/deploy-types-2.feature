Feature: The need types phase 2 adds: a sign-in client, a storage tenant, a variable's entry and a CronJob
  Each is checked as every need is, and fulfilled when its grade is auto:
  auth.sign-in-client drives register-app.py
  on the server; storage.tenant and github.variable-entry propose the entry
  to add; k8s.cronjob runs a Job from the CronJob. No value is shown: every
  fake value holds a canary. (pubsec's gcp.service-account-key is pubsec's to test.)

  Background:
    Given the example service

  # --- auth.sign-in-client -------------------------------------------------------

  Scenario: A registered client whose Secret has both keys is ready
    Given the service signs in with a client of example.eu
    And the client is "registered"
    And the Secret "example-oidc" holds the client
    When I run pubdeploy "walk"
    Then "auth.sign-in-client:example" is ready, "the example.eu client is registered, and Secret example-oidc has its keys"
    And register-app.py came on the server's standard input, with "--status"

  Scenario: A registered client without its Secret has it made on the server, the value never leaving it
    Given the service signs in with a client of example.eu
    And the client is "registered"
    When I run pubdeploy "walk" "--fulfil" "--yes"
    Then "auth.sign-in-client:example" is ready, "(fulfilled)"
    And it prints "fulfilled: made Secret example-oidc in example on the server, from the client kept there"
    And "k8s.secret:example-oidc" is ready
    And no output holds a value

  Scenario: A registered client that lacks this site's redirect is missing, and the walk adds it
    Given the service signs in with a client of example.eu
    And the client is "registered"
    And the Secret "example-oidc" holds the client
    And the client lacks this site's redirect
    When I run pubdeploy "walk"
    Then "auth.sign-in-client:example" is missing, "the example.eu client lacks this site's redirect"
    When I run pubdeploy "walk" "--fulfil" "--yes"
    Then "auth.sign-in-client:example" is ready, "(fulfilled)"
    And it prints "this site is on the client"

  Scenario: A registered client that lacks this site's role is missing
    Given the service signs in with a client of example.eu
    And the client is "registered"
    And the Secret "example-oidc" holds the client
    And the client lacks this site's role
    When I run pubdeploy "walk"
    Then "auth.sign-in-client:example" is missing, "the example.eu client lacks this site's role example"

  Scenario: Without the client's state on the server whether this site is on it is unknown
    Given the service signs in with a client of example.eu
    And the client is "registered"
    And the Secret "example-oidc" holds the client
    And the client cannot be read for this site
    When I run pubdeploy "walk"
    Then "auth.sign-in-client:example" is unknown, "could not be read: no registration"

  Scenario: A client waiting for its approval record has the record written into the approvals file
    Given the service signs in with a client of example.eu
    And the client is "waiting", with the record "_example-auth.example.eu" "approve-example"
    When I run pubdeploy "walk" "--fulfil" "--yes"
    Then "auth.sign-in-client:example" is blocked, "(fulfilled)"
    And it prints "fulfilled: wrote the approval record into ../infra/approvals.json: commit it, merge, apply"
    And the approvals file holds "approve-example"

  Scenario: A client no one signed in for is a person's step
    Given the service signs in with a client of example.eu
    And the client is "none"
    When I run pubdeploy "walk" "--fulfil" "--yes"
    Then "auth.sign-in-client:example" is blocked, "a person signs in"
    And it prints "it prints a link and a code; sign in there as the registrant, with the role example on"
    And stderr does not mention "auth.sign-in-client"

  Scenario: Without the admin channel the client is unknown
    Given the service signs in with a client of example.eu
    And no command runs on the server
    When I run pubdeploy "walk"
    Then "auth.sign-in-client:example" is unknown, "judged over the admin channel only"

  Scenario: A client that declares several roles gives register-app.py each, and is named by the first
    Given the service signs in with a client of example.eu
    And the sign-in client's roles are [{"name": "convergence", "description": "Run fulfils", "set": "convergence"}, {"name": "docs-reviewers", "description": "Sign off docs"}]
    And the client is "registered"
    And the Secret "example-oidc" holds the client
    When I run pubdeploy "walk"
    Then "auth.sign-in-client:convergence" is ready, "the example.eu client is registered, and Secret example-oidc has its keys"
    And register-app.py was given the roles "convergence" and "docs-reviewers"

  Scenario: A role's description may be 200 characters
    Given the service signs in with a client of example.eu
    And the sign-in client's role "example" has a description of 200 characters
    When I check the deploy block
    Then there is no problem

  Scenario: A role's description of more than 200 characters is refused
    Given the service signs in with a client of example.eu
    And the sign-in client's role "example" has a description of 201 characters
    When I check the deploy block
    Then the only problem is "deploy: needs[6] (auth.sign-in-client): roles[0].description must be a description of 1 to 200 characters"

  Scenario Outline: Roles the check refuses are each one named phrase
    Given the service signs in with a client of example.eu
    And the sign-in client's roles are <roles>
    When I check the deploy block
    Then the only problem is "deploy: needs[6] (auth.sign-in-client): <phrase>"

    Examples:
      | roles                                               | phrase                                                                                            |
      | []                                                  | roles must be a list of roles, each an object with a name                                         |
      | "example"                                           | roles must be a list of roles, each an object with a name                                         |
      | ["example"]                                         | roles[0] must be an object with the role's name, and maybe its description and set                |
      | [{"description": "Sign off docs"}]                  | roles[0]: name is missing: the permission's name, as the service checks it                        |
      | [{"name": "Docs"}]                                  | roles[0].name must be a lower-case name                                                           |
      | [{"name": "docs", "set": "Docs Team"}]              | roles[0].set must be a lower-case name                                                            |
      | [{"name": "docs", "description": ""}]               | roles[0].description must be a description of 1 to 200 characters                                 |
      | [{"name": "docs", "owner": "data"}]                 | roles[0]: owner is not a setting of a role; it takes name, description and set                    |
      | [{"name": "docs"}, {"name": "docs", "set": "data"}] | roles[1].name docs is declared twice                                                              |
      | [{"name": "controller"}]                            | roles[0].name must not be controller: the controller is the access page's own, and never in a set |
      | [{"name": "docs", "set": "controller"}]             | roles[0].set must not be controller: the controller is the access page's own, and never in a set  |

  Scenario: A version 1 block's single role is read as a list of one
    Given the service signs in with a client of example.eu
    And the sign-in client names its one role as version 1 did, "example"
    When I check the deploy block
    Then there is no problem
    And the plan has 1 "auth.sign-in-client:example"

  Scenario: A version 2 block takes no single role
    Given the service signs in with a client of example.eu
    And the deploy block's "version" is 2
    And the sign-in client names its one role as version 1 did, "example"
    When I check the deploy block
    Then the problems are
      | problem                                                                                                                                                                                                                  |
      | deploy: needs[6] (auth.sign-in-client): roles is missing                                                                                                                                                                 |
      | deploy: needs[6] (auth.sign-in-client): role is not a setting of auth.sign-in-client; it takes type, name, after, unit, check_seconds, realm, roles, auth, domain, host, state, client_name, register_app, approvals, access and secret |

  # --- storage.tenant -------------------------------------------------------------

  Scenario: A tenant declared with its principals, and deployed, is ready
    Given the service is a private tenant of the storage
    When I run pubdeploy "walk"
    Then "storage.tenant:example" is ready, "tenant example is in example-org/storage's tenants.json, and storage answers 401 for it"

  Scenario: A tenant not declared is missing, and its entry proposed
    Given the service is a private tenant of the storage
    And the storage's tenants.json has no "example"
    When I run pubdeploy "walk" "--fulfil" "--yes"
    Then "storage.tenant:example" is missing
    And it prints "in example-org/storage's tenants.json, add or extend:"
    And it prints "{"private": true, "read": ["k8s:example/app"]}"

  Scenario: A principal the tenant does not list is drift
    Given the service is a private tenant of the storage
    And the storage's tenant "example" lets nothing read
    When I run pubdeploy "walk"
    Then "storage.tenant:example" is drift, "tenant example in example-org/storage does not let k8s:example/app read"

  Scenario: A tenant the need says is private, and tenants.json says is public, is drift
    Given the service is a private tenant of the storage
    And the storage's tenant "example" says it is public
    When I run pubdeploy "walk"
    Then "storage.tenant:example" is drift, "tenant example in example-org/storage is public, and the need says private"

  Scenario: A tenant that does not say whether it is private is private, as storage reads it
    Given the service is a private tenant of the storage
    And the storage's tenant "example" does not say whether it is private
    When I run pubdeploy "walk"
    Then "storage.tenant:example" is ready, "tenant example is in example-org/storage's tenants.json, and storage answers 401 for it"

  Scenario: A tenant declared but not deployed is drift
    Given the service is a private tenant of the storage
    And "https://files.example.eu/example/list?prefix=f/" answers 404
    When I run pubdeploy "walk"
    Then "storage.tenant:example" is drift, "tenant example is declared but not deployed yet"

  Scenario: A public tenant, which storage never lists and answers 405 for, is ready
    Given the service is a public tenant of the storage
    When I run pubdeploy "walk"
    Then "storage.tenant:example" is ready, "tenant example is in example-org/storage's tenants.json, and storage answers 405 for it"

  Scenario: A public tenant storage answers 404 for is declared but not deployed
    Given the service is a public tenant of the storage
    And "https://files.example.eu/example/list?prefix=f/" answers 404
    When I run pubdeploy "walk"
    Then "storage.tenant:example" is drift, "tenant example is declared but not deployed yet"

  Scenario: A public tenant whose files storage lists is drift
    Given the service is a public tenant of the storage
    And "https://files.example.eu/example/list?prefix=f/" answers 200
    When I run pubdeploy "walk"
    Then "storage.tenant:example" is drift, "storage answers 200 for public tenant example"

  # --- github.variable-entry ------------------------------------------------------

  Scenario: A JSON variable with the entry is ready, its value compared and not shown
    Given another repository's variable holds the entry
    When I run pubdeploy "walk"
    Then "github.variable-entry:example-org/releases/RELEASE_STATE/evaluator" is ready, "has /evaluator, the need's value"
    And no output holds a value

  Scenario: A JSON variable without the entry is missing, and the state file's change proposed
    Given another repository's variable holds the entry
    And the variable's entry is not there
    When I run pubdeploy "walk" "--fulfil" "--yes"
    Then "github.variable-entry:example-org/releases/RELEASE_STATE/evaluator" is missing
    And it prints "set /evaluator of variables.RELEASE_STATE to {"version": "1.2.0"}"

  Scenario: An entry of another value is drift
    Given another repository's variable holds the entry
    And the variable's entry is another value
    When I run pubdeploy "walk"
    Then "github.variable-entry:example-org/releases/RELEASE_STATE/evaluator" is drift, "/evaluator of variable RELEASE_STATE in example-org/releases is not the need's value"
    And no output holds a value

  # --- k8s.jwks -------------------------------------------------------------------

  Scenario: A file that pins the cluster's signing keys is ready
    Given the deploy block also needs {"type": "k8s.jwks", "file": "infra/k8s-jwks.json"}
    And the file "infra/k8s-jwks.json" pins the keys key-a=n-a
    When I run pubdeploy "walk"
    Then "k8s.jwks:k8s-jwks" is ready, "pins the cluster's 1 signing key"

  Scenario: A key the cluster rotated in is drift, naming each key, and no walk acts on it
    Given the deploy block also needs {"type": "k8s.jwks", "file": "infra/k8s-jwks.json"}
    And the file "infra/k8s-jwks.json" pins the keys key-a=n-a
    And the cluster signs with the keys key-b=n-b
    When I run pubdeploy "walk" "--fulfil" "--yes"
    Then "k8s.jwks:k8s-jwks" is drift, "does not pin the cluster's signing keys"
    And it prints "the cluster signs with key-b, which infra/k8s-jwks.json does not pin"
    And it prints "infra/k8s-jwks.json pins key-a, which the cluster no longer has"
    And it prints "put the output of `kubectl get --raw /openid/v1/jwks` in infra/k8s-jwks.json"

  Scenario Outline: With keys, a cluster that publishes fewer is drift, as it has no fallback
    Given the deploy block also needs {"type": "k8s.jwks", "file": "infra/k8s-jwks.json", "keys": 2}
    And the file "infra/k8s-jwks.json" pins the keys <pinned>
    And the cluster signs with the keys <pinned>
    When I run pubdeploy "walk"
    Then "k8s.jwks:k8s-jwks" is <state>, "<words>"

    Examples:
      | pinned          | state | words                                                      |
      | key-a=n-a       | drift | the cluster publishes 1 signing key, not the 2 the need asks for |
      | key-a=n-a,key-b=n-b | ready | pins the cluster's 2 signing keys                       |

  Scenario: A key whose material changed under the same kid is drift
    Given the deploy block also needs {"type": "k8s.jwks", "file": "infra/k8s-jwks.json"}
    And the file "infra/k8s-jwks.json" pins the keys key-a=n-old
    When I run pubdeploy "walk"
    Then it prints "key-a differs between infra/k8s-jwks.json and the cluster"

  Scenario: A pinned file that is not a key set is drift
    Given the deploy block also needs {"type": "k8s.jwks", "file": "infra/k8s-jwks.json"}
    And a file "infra/k8s-jwks.json" holding "{}"
    When I run pubdeploy "walk"
    Then "k8s.jwks:k8s-jwks" is drift, "is not a JSON object with the cluster's jwks"

  Scenario: A pinned file in another repository's clone that is not there fails closed, naming that repository
    Given the deploy block also needs {"type": "k8s.jwks", "file": "../shared-infra/infra/k8s-jwks.json", "repository": "example-org/shared-infra", "keys": 2}
    When I run pubdeploy "walk"
    Then "k8s.jwks:k8s-jwks" is drift, "example-org/shared-infra's k8s-jwks.json could not be read"
    And it prints "see that example-org/shared-infra is cloned beside this repository"

  Scenario: The commit the pinned file was read at is said
    Given the deploy block also needs {"type": "k8s.jwks", "file": "infra/k8s-jwks.json", "repository": "example-org/shared-infra"}
    And the file "infra/k8s-jwks.json" pins the keys key-a=n-a
    And a git repository
    And everything is committed with the message "pin"
    When I run pubdeploy "walk"
    Then "k8s.jwks:k8s-jwks" is ready, "example-org/shared-infra's k8s-jwks.json pins the cluster's 1 signing key"
    And it prints "read from repo's clone at"
    And it prints "k8s-jwks.json was last changed in"

  Scenario: A fresh clone of an old repository is not stale
    Given the deploy block also needs {"type": "k8s.jwks", "file": "infra/k8s-jwks.json", "repository": "example-org/shared-infra"}
    And the file "infra/k8s-jwks.json" pins the keys key-a=n-a
    And the file "infra/k8s-jwks.json" was committed 30 days ago
    When I run pubdeploy "walk"
    Then "k8s.jwks:k8s-jwks" is ready, "pins the cluster's 1 signing key"

  Scenario: A clone of the file's repository fetched over a day ago is unknown, as the pin may have moved
    Given the deploy block also needs {"type": "k8s.jwks", "file": "infra/k8s-jwks.json", "repository": "example-org/shared-infra"}
    And the file "infra/k8s-jwks.json" pins the keys key-a=n-a
    And a git repository
    And everything is committed with the message "pin"
    And the clone was last fetched 30 hours ago
    When I run pubdeploy "walk"
    Then "k8s.jwks:k8s-jwks" is unknown, "example-org/shared-infra's clone was last fetched 30 h ago; the pin may have moved"
    And it prints "refresh the clone of example-org/shared-infra"

  Scenario: A cluster answer that is not a key set is unknown
    Given the deploy block also needs {"type": "k8s.jwks", "file": "infra/k8s-jwks.json"}
    And the file "infra/k8s-jwks.json" pins the keys key-a=n-a
    And the cluster's key set is not one
    When I run pubdeploy "walk"
    Then "k8s.jwks:k8s-jwks" is unknown, "is not a JSON key set"

  Scenario: Over the read-only deploy channel the cluster's keys are not read
    Given the deploy block also needs {"type": "k8s.jwks", "file": "infra/k8s-jwks.json"}
    And the file "infra/k8s-jwks.json" pins the keys key-a=n-a
    And the walk reads the cluster over the deploy channel
    When I run pubdeploy "walk"
    Then "k8s.jwks:k8s-jwks" is unknown, "read over the admin channel or from the plane"

  Scenario: Without access to the cluster's keys the need is unknown
    Given the deploy block also needs {"type": "k8s.jwks", "file": "infra/k8s-jwks.json"}
    And the file "infra/k8s-jwks.json" pins the keys key-a=n-a
    And kubectl may not read anything
    When I run pubdeploy "walk"
    Then "k8s.jwks:k8s-jwks" is unknown

  # --- k8s.cronjob ----------------------------------------------------------------

  Scenario: A CronJob that succeeded within twice its schedule's interval is ready
    Given the deploy block also needs {"type": "k8s.cronjob", "name": "worker"}
    When I run pubdeploy "walk"
    Then "k8s.cronjob:worker" is ready, "within 2 h"

  Scenario: A CronJob whose last success is older than that is drift
    Given the deploy block also needs {"type": "k8s.cronjob", "name": "worker"}
    And the CronJob "worker" last succeeded 3 hours ago
    When I run pubdeploy "walk"
    Then "k8s.cronjob:worker" is drift, "over 2 h ago"

  Scenario: A CronJob that never ran is run, and waited for
    Given the deploy block also needs {"type": "k8s.cronjob", "name": "worker"}
    And the CronJob "worker" never succeeded
    When I run pubdeploy "walk" "--fulfil" "--yes"
    Then "k8s.cronjob:worker" is ready, "(fulfilled)"
    And a Job was made from the CronJob "worker"

  Scenario Outline: A Job made from the CronJob by hand, which is not its own, counts when it completed in time
    Given the deploy block also needs {"type": "k8s.cronjob", "name": "worker"}
    And the CronJob "worker" never succeeded
    And the Job "<job>", made from it by hand, completed <hours> hours ago
    When I run pubdeploy "walk"
    Then "k8s.cronjob:worker" is <state>

    Examples:
      | job                               | hours | state   |
      | worker-now                        | 1     | ready   |
      | worker-pubrules-20261107070000      | 1     | ready   |
      | worker-now                        | 3     | drift   |
      | worker-other                      | 1     | missing |

  Scenario: A suspended CronJob is drift, and not acted on
    Given the deploy block also needs {"type": "k8s.cronjob", "name": "worker"}
    And the CronJob "worker" is suspended
    When I run pubdeploy "walk" "--fulfil" "--yes"
    Then "k8s.cronjob:worker" is drift, "is suspended"
    And kubectl was given nothing to write

  Scenario Outline: A schedule pubdeploy cannot read needs within
    Given the deploy block also needs <need>
    And the CronJob "worker" runs on "<schedule>"
    When I run pubdeploy "walk"
    Then "k8s.cronjob:worker" is <state>, "<text>"

    Examples:
      | need                                                       | schedule        | state   | text                                 |
      | {"type": "k8s.cronjob", "name": "worker"}                  | 0 9 1-7 * 1     | unknown | is not one pubdeploy reads           |
      | {"type": "k8s.cronjob", "name": "worker", "within": "36h"} | 0 9 1-7 * 1     | ready   | within 36 h                          |
      | {"type": "k8s.cronjob", "name": "worker"}                  | */15 * * * *    | drift   | over 0.5 h ago                       |
      | {"type": "k8s.cronjob", "name": "worker"}                  | 30 2 * * *      | ready   | within 48 h                          |
      | {"type": "k8s.cronjob", "name": "worker"}                  | @weekly         | ready   | within 336 h                         |

  Scenario: Over the deploy channel the CronJob is read, and running it is unknown
    Given the deploy block also needs {"type": "k8s.cronjob", "name": "worker"}
    And the CronJob "worker" never succeeded
    And the walk reads the cluster over the deploy channel
    When I run pubdeploy "walk" "--fulfil" "--yes"
    Then "k8s.cronjob:worker" is unknown, "not fulfilled: needs the admin channel or the plane"
    And it prints "CronJob worker never ran"
