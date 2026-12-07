Feature: The access converger: the org's access config applied to a realm's client
  auth.access, in an org's release-state, reads the permissions every repository's needs
  declare on the realm's client (auth.sign-in-client on its domain's client, auth.permissions
  on the client it names) and the access block, reads the realm through auth's
  access-converge.py over the admin channel, and plans what to change (access.plan). Each
  scenario's repositories are service (a sign-in client on example.eu declaring data and
  docs-reviewers) and storage (auth.permissions on example.eu declaring storage-review, in the
  set docs-reviewers), and the controller is owner@example.eu.

  Background:
    Given the repository "service" declares on "example.eu" the roles [{"name": "data", "description": "Explore data"}, {"name": "docs-reviewers", "description": "Sign off docs"}]
    And the repository "storage" declares on "example.eu" the roles [{"name": "storage-review", "description": "Read drafts", "set": "docs-reviewers"}]

  Scenario: Each permission lands in its default set, and the org's people are its members
    Given the people are {"anna@example.org": {"sets": ["data", "docs-reviewers"]}}
    When the converger works out what the realm should hold
    Then there is no problem
    And the set "data" holds "data" with the members "anna@example.org"
    And the set "docs-reviewers" holds "docs-reviewers, storage-review" with the members "anna@example.org"
    And the set "docs-reviewers" is described "Sign off docs"

  Scenario Outline: What stops the converger, before it reads the realm
    Given the access sets are <sets>
    And the people are <people>
    When the converger works out what the realm should hold
    Then a problem is "<problem>"

    Examples:
      | sets                                                         | people                                    | problem                                                                     |
      | {"empty": {"description": "Nothing"}}                        | {}                                        | access: sets.empty: no permission reaches it, so it would be an empty set   |
      | {"data": {"permissions": ["example.eu/ghost"]}}               | {}                                        | access: sets.data holds example.eu/ghost, which no need declares            |
      | {}                                                           | {"anna@example.org": {"sets": ["ghost"]}} | access: people.anna@example.org is in ghost, a set no permission reaches    |

  Scenario: A role two repositories declare differently stops it
    Given the repository "other" declares on "example.eu" the roles [{"name": "data", "description": "Something else"}]
    When the converger works out what the realm should hold
    Then a problem is "data is declared by other and by service, differently: give it one description and one set"

  Scenario: A role without a description stops it
    Given the repository "other" declares on "example.eu" the roles [{"name": "plain"}]
    When the converger works out what the realm should hold
    Then a problem is "plain has no description: give it one in other's need"

  Scenario: An override that only repeats the defaults is noted, not refused
    Given the access sets are {"data": {"permissions": ["example.eu/data"]}}
    When the converger works out what the realm should hold
    Then there is no problem
    And it notes "access: sets.data.permissions only repeats what the needs give it"

  Scenario: A realm that holds the config plans nothing
    Given the people are {"anna@example.org": {"sets": ["data"]}}
    And the realm holds what the config wants
    When the converger plans
    Then it plans no operation
    And it reports nothing

  Scenario: Without a record of what was last applied, every grant Keycloak lacks is "missing in Keycloak"
    Given the people are {"anna@example.org": {"sets": ["data"]}}
    And the realm holds what the config wants
    But the realm's set "data" has no members
    When the converger plans
    Then it plans "put anna@example.org in the set data (missing in Keycloak)"

  Scenario: Taken away outside config since the last apply: reported, never put back
    Given the people are {"anna@example.org": {"sets": ["data"]}}
    And the realm holds what the config wants
    And that is what was last applied
    But the realm's set "data" has no members
    When the converger plans
    Then it plans no operation
    And it reports "anna@example.org was taken out of the set data outside config: put them back with a pull request, or take them out of config"

  Scenario: Added in config since the last apply: applied
    Given the realm holds what the config wants
    And that is what was last applied
    And the people are {"bob@example.org": {"sets": ["data"]}}
    And the realm has the account "bob@example.org"
    When the converger plans
    Then it plans "put bob@example.org in the set data (added in config)"

  Scenario: Access Keycloak gives beyond config is taken away
    Given the realm holds what the config wants
    And the realm's set "data" also has the member "eve@example.org"
    And the realm's set "data" also holds "docs-reviewers"
    When the converger plans
    Then it plans "take eve@example.org out of the set data (not in config)"
    And it plans "take docs-reviewers from the set data (not in config)"

  Scenario: A new person is invited; a switched-off one is off-limits
    Given the realm holds what the config wants
    And the people are {"new@example.org": {"sets": ["data"]}, "gone@example.org": {"sets": ["data"]}}
    And the realm has the switched-off account "gone@example.org"
    When the converger plans
    Then it plans "make an account for new@example.org and send the invitation (the only email the converger causes)"
    And it plans "put new@example.org in the set data (missing in Keycloak)"
    And it reports "gone@example.org is in config for data, and their account is switched off or removed: off-limits, pending removal from config"
    And it plans nothing for "gone@example.org"

  Scenario: Deletions and controllers are only reported
    Given the realm holds what the config wants
    And the realm also has the set "old" and the permission "retired"
    And the realm's controller is "someone@example.org"
    When the converger plans
    Then it plans no operation
    And it reports "the set old is in Keycloak and no permission reaches it in config: deleting it takes an explicit Approve of its own"
    And it reports "the permission retired is in Keycloak and no need declares it: deleting it takes an explicit Approve of its own"
    And it reports "controllers in Keycloak are someone@example.org, config says owner@example.eu: the converger never changes controllers; do it by hand"

  Scenario: The need reads every repository's needs, the realm over the admin channel, and checks
    Given the realm holds what the config wants
    And the realm's set "data" has no members
    And the people are {"anna@example.org": {"sets": ["data"]}}
    When the auth.access need is checked
    Then its state is "drift"
    And its details hold "put anna@example.org in the set data (missing in Keycloak)"
    And the admin channel ran access-converge.py --status, its secret set on the server and named on no command line

  Scenario: A repository whose needs cannot be read makes the check unknown, never "declares nothing"
    Given GitHub refuses to show the repository "storage"
    When the auth.access need is checked
    Then its state is "unknown"
    And its summary says "the needs of example-org/storage could not be read"

  Scenario: The fulfil applies the plan on the script's standard input, and records what it applied
    Given the realm holds what the config wants
    And the realm's set "data" has no members
    And the people are {"anna@example.org": {"sets": ["data"]}}
    When the auth.access need is fulfilled
    Then the admin channel was given the plan on standard input, not on the command line
    And a deployment in the environment "access" was recorded with a success status
