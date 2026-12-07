Feature: The deploy block's version, and the bump that moves a block to it
  A deploy block names its version; one that names none is version 1. pubdeploy
  reads a block of every version it has a step from as the current one, 2, and
  `pubdeploy bump`, which the nightly runs through `pubrules bump`, writes the
  block back at 2, editing the text where it changes so the rest of the file
  keeps its layout. Version 2 lists a sign-in client's roles, where version 1
  named one role.

  Scenario: Bump writes a version 1 block at version 2, the rest of the file as it was
    Given a scratch directory
    And a file "pubrules.json" holding:
      """
      {
        "kind": "service",
        "deploy": {
          "providers": [{"distribution": "pubsec", "wheel": "pubsec.whl", "sha256": "aa"}],
          "namespace": "example",
          "needs": [
            {"type": "auth.sign-in-client", "realm": "team", "role": "example", "domain": "example.eu"}
          ]
        }
      }
      """
    When the deploy block is bumped
    Then the result is "["updated  pubrules.json (deploy block version 1 -> 2)"]"
    And the file "pubrules.json" holds:
      """
      {
        "kind": "service",
        "deploy": {
          "version": 2,
          "providers": [{"distribution": "pubsec", "wheel": "pubsec.whl", "sha256": "aa"}],
          "namespace": "example",
          "needs": [
            {"type": "auth.sign-in-client", "realm": "team", "roles": [{"name": "example"}], "domain": "example.eu"}
          ]
        }
      }
      """

  Scenario: Bump writes the whole file when an edit in place would not read as the new block
    Given a scratch directory
    And a file "pubrules.json" holding "{"deploy": {"version": 1, "namespace": "example", "needs": [{"type": "auth.sign-in-client", "role": "example"}]}}"
    When the deploy block is bumped
    Then the result is "["updated  pubrules.json (deploy block version 1 -> 2)"]"
    And the JSON in "pubrules.json" is:
      """
      {"deploy": {"version": 2, "namespace": "example", "needs": [{"type": "auth.sign-in-client", "roles": [{"name": "example"}]}]}}
      """

  Scenario: Bump leaves a block already at version 2 as it is
    Given a scratch directory
    And a file "pubrules.json" holding "{"deploy": {"version": 2, "namespace": "example", "needs": [{"type": "auth.sign-in-client", "roles": [{"name": "example"}]}]}}"
    When the deploy block is bumped
    Then the result is "[]"
    And nothing was written

  Scenario Outline: Bump leaves alone what has no deploy block to move
    Given a scratch directory
    And a file "pubrules.json" holding "<text>"
    When the deploy block is bumped
    Then the result is "[]"
    And nothing was written

    Examples:
      | text                                  |
      | {"kind": "package"}                   |
      | {"deploy": []}                        |
      | {"deploy": {"version": 3}}            |

  Scenario: Bump without pubrules.json writes nothing
    Given a scratch directory
    When the deploy block is bumped
    Then the result is "[]"
    And nothing was written

  Scenario: A block of a version pubdeploy has no step from is named
    Given the example service
    And the deploy block's "version" is 3
    When I check the deploy block
    Then the only problem is "deploy: version must be 2, or left out for version 1"
