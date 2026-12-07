Feature: The access block of an org's release-state: who may use what
  An org's release-state (state.json) holds its access block: the controllers, what the org
  changes of the permission sets (a set's description, permissions it holds besides its
  defaults), and each person, by address, with their sets. pubdeploy owns it, as it owns the
  needs whose roles land in the default sets, and checks it as written; the access converger
  applies it. `pubdeploy access-check` checks a state.json's block.

  Background:
    Given the example service

  Scenario: A sound block, with a hand-made set holding a permission no need declares yet
    Given the access block is {"version": 1, "controllers": ["owner@example.eu"], "sets": {"docs-reviewers": {"description": "Sign off docs", "permissions": ["example.eu/docs-reviewers", "example.eu/example-review"]}}, "people": {"someone@example.org": {"sets": ["data", "docs-reviewers"]}, "invited@example.org": {"sets": []}}}
    When I check the access block
    Then there is no problem

  Scenario: Only the controllers are needed, and the version may be left out
    Given the access block is {"controllers": ["owner@example.eu"]}
    When I check the access block
    Then there is no problem

  Scenario Outline: What the block refuses is each one named phrase
    Given the access block is <block>
    When I check the access block
    Then the only problem is "<phrase>"

    Examples:
      | block                                                                                                      | phrase                                                                                                          |
      | []                                                                                                         | access must be an object, with controllers and maybe version, sets and people                                   |
      | {}                                                                                                         | access: controllers is missing: who controls access: at least one address                                      |
      | {"controllers": []}                                                                                        | access: controllers must be a list of at least one address                                                     |
      | {"controllers": ["Owner@example.eu"]}                                                                      | access: controllers[0] must be an email address, in lower case                                                 |
      | {"controllers": ["owner@example.eu", "owner@example.eu"]}                                                  | access: controllers lists owner@example.eu twice                                                               |
      | {"version": 2, "controllers": ["owner@example.eu"]}                                                        | access: version must be 1, or left out                                                                          |
      | {"controllers": ["owner@example.eu"], "groups": {}}                                                        | access: groups is not a setting; it takes version, controllers, sets and people                                 |
      | {"controllers": ["owner@example.eu"], "sets": {"Docs": {"description": "Docs"}}}                           | access: sets: Docs must be a set's name, in lower case                                                          |
      | {"controllers": ["owner@example.eu"], "sets": {"controller": {"description": "All"}}}                      | access: sets: controller is no set: the controller holds every permission as controller                         |
      | {"controllers": ["owner@example.eu"], "sets": {"docs": {}}}                                                | access: sets.docs changes nothing: give its description, permissions or both                                    |
      | {"controllers": ["owner@example.eu"], "sets": {"docs": {"description": ""}}}                               | access: sets.docs.description must be a description of 1 to 200 characters                                     |
      | {"controllers": ["owner@example.eu"], "sets": {"docs": {"permissions": ["docs-reviewers"]}}}               | access: sets.docs.permissions[0] must be a permission, CLIENT/ROLE, such as example.eu/docs-reviewers          |
      | {"controllers": ["owner@example.eu"], "sets": {"docs": {"permissions": []}}}                               | access: sets.docs.permissions must be a list of permissions, each CLIENT/ROLE                                  |
      | {"controllers": ["owner@example.eu"], "sets": {"docs": {"permissions": ["a.eu/x", "a.eu/x"]}}}             | access: sets.docs.permissions lists a.eu/x twice                                                               |
      | {"controllers": ["owner@example.eu"], "sets": {"docs": {"owner": "x"}}}                                    | access: sets.docs: owner is not a setting of a set; it takes description and permissions                       |
      | {"controllers": ["owner@example.eu"], "people": {"Someone@example.org": {"sets": []}}}                     | access: people: Someone@example.org must be an email address, in lower case                                    |
      | {"controllers": ["owner@example.eu"], "people": {"someone@example.org": {}}}                               | access: people.someone@example.org: sets is missing                                                            |
      | {"controllers": ["owner@example.eu"], "people": {"someone@example.org": {"sets": ["Data"]}}}               | access: people.someone@example.org.sets[0] must be a set's name, in lower case                                 |
      | {"controllers": ["owner@example.eu"], "people": {"someone@example.org": {"sets": ["data", "data"]}}}       | access: people.someone@example.org.sets lists data twice                                                       |
      | {"controllers": ["owner@example.eu"], "people": {"someone@example.org": {"sets": ["controller"]}}}         | access: people.someone@example.org.sets: controller is no set; controllers are listed in controllers           |
      | {"controllers": ["owner@example.eu"], "people": {"owner@example.eu": {"sets": ["data"]}}}                  | access: people.owner@example.eu is a controller, and a controller is in no set: take data from their sets     |

  Scenario: A controller may be listed among the people with no sets
    Given the access block is {"controllers": ["owner@example.eu"], "people": {"owner@example.eu": {"sets": []}}}
    When I check the access block
    Then there is no problem

  Scenario: access-check passes a state.json whose block is sound
    Given the state.json holds the access block {"controllers": ["owner@example.eu"], "people": {"someone@example.org": {"sets": ["data"]}}}
    When I run pubdeploy "access-check"
    Then it succeeds
    And it prints "access: sound: 1 controller(s), 0 set(s) changed, 1 people"

  Scenario: access-check fails a state.json whose block is not
    Given the state.json holds the access block {"controllers": []}
    When I run pubdeploy "access-check" "state.json"
    Then it fails
    And stderr mentions "access: controllers must be a list of at least one address"

  Scenario: access-check says a state.json has no block, and fails nothing
    Given the state.json is {"owner": "example-org"}
    When I run pubdeploy "access-check"
    Then it succeeds
    And it prints "access: state.json has no access block"

  Scenario: access-check fails a state.json it cannot read
    Given the state.json is not JSON
    When I run pubdeploy "access-check"
    Then it fails
    And stderr mentions "access: state.json cannot be read as JSON (JSONDecodeError)"

  Scenario: access-check reads no file outside the working directory
    When I run pubdeploy "access-check" "/etc/hostname"
    Then it fails
    And stderr mentions "the state.json"
