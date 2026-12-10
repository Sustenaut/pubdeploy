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

  Scenario: A repository the engine doesn't walk still declares its permissions
    Given the state file has deploy off for "storage"
    And the realm holds what the config wants
    When the auth.access need is checked
    Then its state is "ready"

  Scenario: A listed repository without a pubrules.json declares nothing
    Given the state file lists "docs", which has no pubrules.json
    And the realm holds what the config wants
    When the auth.access need is checked
    Then its state is "ready"

  Scenario: A listed repository GitHub does not show makes the check unknown
    Given the state file lists "gone", which GitHub does not show
    When the auth.access need is checked
    Then its state is "unknown"
    And its summary says "the needs of example-org/gone could not be read"

  Scenario: The fulfil applies the plan on the script's standard input, and records what it applied
    Given the realm holds what the config wants
    And the realm's set "data" has no members
    And the people are {"anna@example.org": {"sets": ["data"]}}
    When the auth.access need is fulfilled
    Then the admin channel was given the plan on standard input, not on the command line
    And a deployment in the environment "access" was recorded with a success status

  Scenario: A realm that holds the config is ready
    Given the people are {"anna@example.org": {"sets": ["data"]}}
    And the realm holds what the config wants
    When the auth.access need is checked
    Then its state is "ready"

  Scenario: Differences it only reports leave the check drifted, and not the fulfil's to fix
    Given the realm holds what the config wants
    And the realm also has the set "old" and the permission "retired"
    When the auth.access need is checked
    Then its state is "drift"
    And it is not the fulfil's to fix

  Scenario: The last apply is read from the newest deployment whose newest status is success
    Given the realm holds what the config wants
    And that is what was last applied, recorded as a deployment
    And the people are {"bob@example.org": {"sets": ["data"]}}
    And the realm has the account "bob@example.org"
    When the auth.access need is checked
    Then its details hold "put bob@example.org in the set data (added in config)"

  Scenario: Deployments GitHub won't show make the check unknown
    Given GitHub refuses to show the deployments
    When the auth.access need is checked
    Then its state is "unknown"
    And its summary says "the last applied access could not be read"

  Scenario Outline: What the realm's script answers that the check can't use
    Given the admin channel answers --status with exit <code> and "<said>"
    When the auth.access need is checked
    Then its state is "unknown"
    And its summary says "<summary>"

    Examples:
      | code | said        | summary                                   |
      | 127  | -           | the realm is read over the admin channel  |
      | 1    | refused: no | access-converge.py --status gave no status |

  Scenario: In the engine, without cluster_admin and script, the fix names both ways to reach the realm
    Given the walk runs in the engine, on the plane
    When the auth.access need is checked
    Then its state is "unknown"
    And its fix says "give the need cluster_admin and script"
    And its fix says "walk this repository from a laptop with the auth checkout beside it"

  Scenario: On the plane, the check reads the realm as its view-only client, the script from GitHub
    Given the people are {"anna@example.org": {"sets": ["data"]}}
    And the realm holds what the config wants
    And the need reaches the realm on the plane at http://keycloak.auth.svc:8080, the script from OWNER/auth/access-converge.py
    And the walk was given the reader's secret
    When the auth.access need is checked
    Then its state is "ready"
    And every command ran in the walk's process as "the reader", with the script from GitHub
    And no secret is on any command line
    And its details hold "access-converge.py from example-org/auth@aaaaaaaaaaaa:access-converge.py"

  Scenario: On the plane without the reader's secret, the check is unknown and says what it lacks
    Given the need reaches the realm on the plane at http://keycloak.auth.svc:8080, the script from OWNER/auth/access-converge.py
    When the auth.access need is checked
    Then its state is "unknown"
    And its fix says "AUTH_ACCESS_READER_SECRET"

  Scenario: On the plane, a script GitHub won't show makes the check unknown
    Given the need reaches the realm on the plane at http://keycloak.auth.svc:8080, the script from OWNER/auth/access-converge.py
    And the walk was given the reader's secret
    And GitHub refuses to show the auth repository
    When the auth.access need is checked
    Then its state is "unknown"
    And its summary says "could not be read through GitHub"

  Scenario: On the plane, a fulfil applies as the admin client, its secret read from the Secret in its own namespace
    Given the realm holds what the config wants
    And the realm's set "data" has no members
    And the people are {"anna@example.org": {"sets": ["data"]}}
    And the need reaches the realm on the plane at http://keycloak.auth.svc:8080, the script from OWNER/auth/access-converge.py
    When the auth.access need is fulfilled
    Then its state is "ready"
    And a deployment in the environment "access" was recorded with a success status
    And every command ran in the walk's process as "the admin client", with the script from GitHub
    And no secret is on any command line

  Scenario: Without the script beside the repository, the check is unknown
    Given there is no access-converge.py
    When the auth.access need is checked
    Then its state is "unknown"
    And its summary says "no access-converge.py at converge.py"

  Scenario Outline: A state file the converger cannot use blocks it
    Given the state file is <state>
    When the auth.access need is checked
    Then its state is "blocked"
    And its summary says "<summary>"

    Examples:
      | state                                       | summary                        |
      | not json                                    | cannot be read                 |
      | {"owner": "example-org", "repos": {}}       | has no access block            |
      | {"owner": "example-org", "access": {}}      | the access block is not sound  |

  Scenario: A config problem blocks the check, naming it
    Given the people are {"anna@example.org": {"sets": ["ghost"]}}
    When the auth.access need is checked
    Then its state is "blocked"
    And its details hold "access: people.anna@example.org is in ghost, a set no permission reaches"

  Scenario: A plan the realm stops partway is a failed fulfil, with what was done
    Given the realm holds what the config wants
    And the realm's set "data" has no members
    And the people are {"anna@example.org": {"sets": ["data"]}}
    And the realm refuses the plan after one change
    When the auth.access need is fulfilled
    Then its state is "missing"
    And its summary says "the realm took 1 of 2 changes"
    And no deployment was recorded

  Scenario: A deployment GitHub refuses to record leaves the fulfil done, and says so
    Given the realm holds what the config wants
    And the realm's set "data" has no members
    And the people are {"anna@example.org": {"sets": ["data"]}}
    And GitHub refuses to record deployments
    When the auth.access need is fulfilled
    Then its state is "ready"
    And its details hold a line starting "not recorded as applied"

  Scenario Outline: The commit a deployment is recorded at is read from .git
    Given the checkout's .git is <git>
    When the converger reads the checkout's commit
    Then the checkout's commit is "<commit>"

    Examples:
      | git                                                                                    | commit                                   |
      | detached at 0123456789abcdef0123456789abcdef01234567                                   | 0123456789abcdef0123456789abcdef01234567 |
      | on main, a loose ref at 89abcdef0123456789abcdef0123456789abcdef                       | 89abcdef0123456789abcdef0123456789abcdef |
      | on main, a packed ref at fedcba9876543210fedcba9876543210fedcba98                      | fedcba9876543210fedcba9876543210fedcba98 |
      | missing                                                                                | none                                     |

  Scenario: An override on another client is noted and left alone
    Given the access sets are {"data": {"permissions": ["other.eu/thing"]}}
    When the converger works out what the realm should hold
    Then it notes "access: sets.data holds other.eu/thing, on a client this converger does not apply (example.eu): left alone"

  Scenario: Remove person runs access-converge.py --remove as the admin client, and changes no config
    When "owner@example.eu" removes "Anna@Example.org" through the auth.access need
    Then its state is "ready"
    And its summary says "removed anna@example.org from the realm team"
    And its details hold "switched anna@example.org off and stamped it removed"
    And the script ran with "--remove anna@example.org --by owner@example.eu --realm team", nothing on its standard input but the script

  Scenario: Remove person takes them out of the record of what was applied, so a later Fulfil can put them back in
    Given the people are {"anna@example.org": {"sets": ["data"]}}
    And the realm holds what the config wants
    And that is what was last applied, recorded as a deployment
    When "owner@example.eu" removes "anna@example.org" through the auth.access need
    Then its state is "ready"
    And the record of what was applied was amended at its commit, without "anna@example.org" in any set
    And its details hold "the record of what was applied no longer has anna@example.org in data"

  Scenario: Remove person of someone the record never had amends nothing
    Given the people are {"anna@example.org": {"sets": ["data"]}}
    And the realm holds what the config wants
    And that is what was last applied, recorded as a deployment
    When "owner@example.eu" removes "bob@example.org" through the auth.access need
    Then its state is "ready"
    And no deployment was recorded

  Scenario: A record GitHub refuses to amend leaves Remove person done, and says so
    Given the people are {"anna@example.org": {"sets": ["data"]}}
    And the realm holds what the config wants
    And that is what was last applied, recorded as a deployment
    And GitHub refuses to record deployments
    When "owner@example.eu" removes "anna@example.org" through the auth.access need
    Then its state is "ready"
    And a detail line says "not amended" and "the record of what was applied still has anna@example.org in data"

  Scenario: A record GitHub won't show leaves Remove person done, and says so
    Given GitHub refuses to show the deployments
    When "owner@example.eu" removes "anna@example.org" through the auth.access need
    Then its state is "ready"
    And its details hold a line starting "not amended: the last applied access could not be read"

  Scenario: On the plane, Remove person runs as the admin client, the script from GitHub
    Given the need reaches the realm on the plane at http://keycloak.auth.svc:8080, the script from OWNER/auth/access-converge.py
    When "owner@example.eu" removes "anna@example.org" through the auth.access need
    Then its state is "ready"
    And every command ran in the walk's process as "the admin client", with the script from GitHub
    And no secret is on any command line

  Scenario: What the script refuses fails the removal, with its reason
    When "owner@example.eu" removes "owner@example.eu" through the auth.access need
    Then its state is "missing"
    And its summary says "owner@example.eu could not be removed"
    And its fix says "nobody removes themselves"

  Scenario: Put back runs access-converge.py --restore for the need's client
    When "owner@example.eu" puts back "Anna@Example.com" through the auth.access need
    Then its state is "ready"
    And its summary says "put anna@example.com back in the realm team: switched on, unstamped and invited"
    And its details hold "sent anna@example.com a new invitation"
    And the script ran with "--restore anna@example.com --by owner@example.eu --realm team --client example.eu", nothing on its standard input but the script

  Scenario: What the script refuses fails Put back, with its reason and the hand step
    When "owner@example.eu" puts back "anna@example.org" through the auth.access need
    Then its state is "missing"
    And its summary says "anna@example.org could not be put back in the realm team"
    And its fix says "was not removed by Remove person"
    And its fix says "delete its removed stamp attribute"

  Scenario: Resend invitation runs access-converge.py --resend for the need's client
    When "owner@example.eu" resends "anna@example.org"'s invitation through the auth.access need
    Then its state is "ready"
    And its summary says "sent anna@example.org the invitation again"
    And the script ran with "--resend anna@example.org --by owner@example.eu --realm team --client example.eu", nothing on its standard input but the script

  Scenario Outline: Put back and Resend need two addresses, and run nothing without them
    When "<by>" <does> "<address>"<what> through the auth.access need
    Then its state is "blocked"
    And its summary says "<name> needs the address and who asked"
    And nothing ran

    Examples:
      | by               | does      | address          | what            | name              |
      | owner@example.eu | puts back | not an address   |                 | Put back          |
      | -                | resends   | anna@example.org | 's invitation   | Resend invitation |

  Scenario Outline: Remove person needs two addresses, and runs nothing without them
    When "<by>" removes "<address>" through the auth.access need
    Then its state is "blocked"
    And nothing ran

    Examples:
      | by               | address          |
      | owner@example.eu | not an address   |
      | -                | anna@example.org |
