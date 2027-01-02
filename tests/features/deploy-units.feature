Feature: A deploy block's units, each walked and journaled on its own
  The top level is the unit its namespace names; `units` adds more, each
  with its own namespace, overlay, gate and host, sharing the workflow and
  every need with no `unit`. When the workflow calls k8s-deploy.yml, its
  deploys lines and the units must agree, and it must start on
  workflow_run of main, with actions: read, and on workflow_dispatch, by
  which a walk's fulfil runs it. A unit from release is deployed by the
  release workflow instead, which calls k8s-deploy-release.yml and starts
  on workflow_dispatch alone, with a required version.

  Background:
    Given the example service
    And the deploy block has the unit "other", in "example-other", from "k8s-other", gated by "DEPLOY_OTHER"

  Scenario: A unit's plan has its own namespace and gate, the shared needs, and those scoped to it
    Given the deploy block also needs {"type": "k8s.secret", "name": "example-other-env", "unit": "other"}
    When I load the plan for the unit "other"
    Then its needs include
      | id                                   | implied_by |
      | k8s.namespace:example-other          | namespace  |
      | github.gate:example-other            | gate       |
      | k8s.secret:example-other-env         |            |
      | upstream:storage                     |            |
      | github.secret:EXAMPLE_TOKEN          | to_github  |
    And the plan has no "dns.site:example.example.eu"
    And the plan has no "github.gate:example"

  Scenario: A need scoped to another unit is not the top level's
    Given the deploy block also needs {"type": "k8s.secret", "name": "example-other-env", "unit": "other"}
    When I load the plan
    Then the plan has no "k8s.secret:example-other-env"

  Scenario: Without --unit every unit is walked, each its own journal
    When I run pubdeploy "walk" "--json"
    Then the exit code is 1
    And the journals are of the units "example, other"
    And the journal of "other" says "k8s.namespace:example-other" is missing

  Scenario: --unit walks one
    When I run pubdeploy "walk" "--unit" "other" "--json"
    Then the journals are of the units "other"

  Scenario: A unit the block does not have is refused
    When I run pubdeploy "walk" "--unit" "nowhere"
    Then the exit code is 2
    And stderr mentions "--unit nowhere is no unit of the deploy block; it has example, other"

  Scenario: A need naming no unit is a problem
    Given the deploy block also needs {"type": "upstream", "name": "files", "health": "https://files.example.eu/", "unit": "nowhere"}
    When I check the deploy block
    Then the only problem is "deploy: needs[6]: unit nowhere is no unit of the block; it has example and other"

  Scenario: A unit's overlay must hold a kustomization
    Given the file "k8s-other/kustomization.yaml" is removed
    When I check the deploy block
    Then the only problem is "deploy: overlay k8s-other (unit other) has no kustomization.yaml"

  Scenario: The deploys lines and the units agree
    Given the deploy workflow calls k8s-deploy.yml "v0.1.0" deploying "k8s example DEPLOY_EXAMPLE; k8s-other example-other DEPLOY_OTHER"
    When I check the workflow against the units
    Then there is no problem

  Scenario: Each deploys line gives its directory, its unit and the variable that turns it on
    When I read the deploys lines "k8s example; k8s-other example-other DEPLOY_OTHER; stray"
    Then the lines are "k8s, example, " and "k8s-other, example-other, DEPLOY_OTHER"

  Scenario: A unit without its deploys line, and a line without its unit, are both named
    Given the deploy workflow calls k8s-deploy.yml "v0.1.0" deploying "k8s example; k8s-third example-third"
    When I check the workflow against the units
    Then the problems are
      | problem |
      | deploy: unit other (k8s-other, namespace example-other) is no deploys line of deploy.yml: add "k8s-other example-other" to its deploys |
      | deploy: deploy.yml's deploys line "k8s-third example-third" is no unit of the deploy block: add it to deploy.units, or drop the line |

  Scenario: sync --check fails when they disagree
    Given the example service's managed files are in step
    And the deploy workflow calls k8s-deploy.yml "v0.1.0" deploying "k8s example"
    When I run pubdeploy "sync-check" "--check"
    Then the exit code is 1
    And stderr mentions "deploy: unit other (k8s-other, namespace example-other) is no deploys line of deploy.yml"

  Scenario: A deploy started by push names the two lines to change
    Given the deploy workflow calls k8s-deploy.yml "v0.1.0" deploying "k8s example; k8s-other example-other", on push
    When I check the workflow against the units
    Then the only problem starts "deploy: deploy.yml calls k8s-deploy.yml, which deploys what a run of main tested and records each deploy, and a walk runs it by hand: under on, have"
    And the problem names "workflow_run: { workflows: [main], types: [completed], branches: [main] }", "workflow_dispatch: {}" and "permissions: { actions: read, contents: read, deployments: write, packages: write }"

  Scenario: A deploy the gate's fulfil cannot run by hand names the lines too
    Given the deploy workflow calls k8s-deploy.yml "v0.1.0" deploying "k8s example; k8s-other example-other", on workflow_run alone
    When I check the workflow against the units
    Then the only problem starts "deploy: deploy.yml calls k8s-deploy.yml, which deploys what a run of main tested and records each deploy, and a walk runs it by hand"

  Scenario: An image.yml that builds what the deploy workflow would is no problem
    Given the deploy workflow calls k8s-deploy.yml "v0.1.0" deploying "k8s example; k8s-other example-other"
    And image.yml calls k8s-image.yml for the image "ghcr.io/example-org/example", on push to main
    When I check the workflow against the units
    Then there is no problem

  Scenario: An image.yml that builds something else, or not each commit, is named
    Given the deploy workflow calls k8s-deploy.yml "v0.1.0" deploying "k8s example; k8s-other example-other"
    And image.yml calls k8s-image.yml for the image "ghcr.io/example-org/other", on push to main
    When I check the workflow against the units
    Then the only problem starts "deploy: image.yml builds the image 'ghcr.io/example-org/other', and deploy.yml deploys no such image"
    Given image.yml calls k8s-image.yml for the image "ghcr.io/example-org/example", on push to main, after one for "ghcr.io/example-org/example", checked by "true"
    When I check the workflow against the units
    Then the only problem starts "deploy: image.yml and deploy.yml give ghcr.io/example-org/example a different check"
    Given image.yml calls k8s-image.yml for the image "ghcr.io/example-org/example", on push to other
    When I check the workflow against the units
    Then the only problem starts "deploy: image.yml builds the image of each commit on main"

  Scenario Outline: A patch.yml gives what the deploy workflow gives, and can be started: <why>
    Given the deploy workflow calls k8s-deploy.yml "v0.1.0" deploying "k8s example; k8s-other example-other"
    And "<file>" calls k8s-patch.yml for the image "<image>" deploying "<deploys>", on "<on>"
    When I check the workflow against the units
    Then <problem>

    Examples:
      | why                      | file      | image                       | deploys                                | on                                        | problem |
      | it does                  | patch.yml | ghcr.io/example-org/example | k8s-other example-other; k8s example   | { schedule: [x], workflow_dispatch: {} }  | there is no problem |
      | another image            | patch.yml | ghcr.io/example-org/other   | k8s-other example-other; k8s example   | { schedule: [x], workflow_dispatch: {} }  | the only problem starts "deploy: patch.yml builds the image 'ghcr.io/example-org/other', and deploy.yml deploys no such image" |
      | a unit is left out       | patch.yml | ghcr.io/example-org/example | k8s example                            | { schedule: [x], workflow_dispatch: {} }  | the only problem starts "deploy: patch.yml and deploy.yml give different deploys lines" |
      | what starts it is elsewhere | patch.yml | ghcr.io/example-org/example | k8s-other example-other; k8s example | { workflow_dispatch: {} }               | there is no problem |
      | nothing but the clock    | patch.yml | ghcr.io/example-org/example | k8s-other example-other; k8s example   | { schedule: [x] }                         | the only problem starts "deploy: patch.yml is started by hand, or by what starts the night's runs" |
      | a name nobody looks for  | night.yml | ghcr.io/example-org/example | k8s-other example-other; k8s example   | { schedule: [x], workflow_dispatch: {} }  | the only problem starts "deploy: night.yml calls k8s-patch.yml, and no image is taken from it: name it patch.yml" |

  Scenario Outline: A patch.yml that deploys names a workflow that takes what it gives: <why>
    Given the deploy workflow calls k8s-deploy.yml "v0.1.0" deploying "k8s example; k8s-other example-other"
    And it takes "<takes>" by hand and passes on "<passes>"
    And "patch.yml" calls k8s-patch.yml for the image "ghcr.io/example-org/example" deploying "k8s-other example-other; k8s example", on "{ workflow_dispatch: {} }"
    And it deploys with "<workflow>"
    When I check the workflow against the units
    Then <problem>

    Examples:
      | why                       | takes                 | passes                | workflow   | problem |
      | it does                   | commit, digest, patch | commit, digest, patch | deploy.yml | there is no problem |
      | an input is not there     | commit, digest        | commit, digest, patch | deploy.yml | the only problem starts "deploy: patch.yml deploys with deploy.yml, which must take commit, digest and patch" |
      | an input leads nowhere    | commit, digest, patch | commit                | deploy.yml | the only problem starts "deploy: patch.yml deploys with deploy.yml, which must take commit, digest and patch" |
      | another workflow is named | commit, digest, patch | commit, digest, patch | other.yml  | the only problem starts "deploy: patch.yml deploys with other.yml, and deploy.yml is what deploys" |

  Scenario: A patch.yml deploys nothing where one digest would go to several images
    Given the deploy workflow calls k8s-deploy.yml "v0.1.0" deploying "k8s example; k8s-other example-other"
    And it takes "commit, digest, patch" by hand and passes on "commit, digest, patch"
    And it calls k8s-deploy.yml for another image too
    And "patch.yml" calls k8s-patch.yml for the image "ghcr.io/example-org/example" deploying "k8s-other example-other; k8s example", on "{ workflow_dispatch: {} }"
    And it deploys with "deploy.yml"
    When I check the workflow against the units
    Then the only problem starts "deploy: patch.yml deploys with deploy.yml, which calls k8s-deploy.yml more than once"

  Scenario: A unit from release is a deploys line of the release workflow, not of the deploy workflow
    Given the unit "other" is from "release"
    And the deploy workflow calls k8s-deploy.yml "v0.1.0" deploying "k8s example"
    And the release workflow calls k8s-deploy-release.yml "v0.1.0" deploying "k8s-other example-other DEPLOY_OTHER"
    When I check the workflow against the units
    Then there is no problem

  Scenario: A unit from release on the deploy workflow is named, with its from
    Given the unit "other" is from "release"
    And the deploy workflow calls k8s-deploy.yml "v0.1.0" deploying "k8s example; k8s-other example-other"
    And the release workflow calls k8s-deploy-release.yml "v0.1.0" deploying "k8s-other example-other"
    When I check the workflow against the units
    Then the only problem is "deploy: deploy.yml's deploys line "k8s-other example-other" is unit other, which is from release, not main: drop the line, or set the unit's from to main"

  Scenario: A unit from release without the release workflow is named
    Given the unit "other" is from "release"
    And the deploy workflow calls k8s-deploy.yml "v0.1.0" deploying "k8s example"
    When I check the workflow against the units
    Then the only problem is "deploy: unit other is from release, and deploy-live.yml is not in .github/workflows: add it, calling k8s-deploy-release.yml"

  Scenario: A unit from release missing from the release workflow is named
    Given the unit "other" is from "release"
    And the deploy workflow calls k8s-deploy.yml "v0.1.0" deploying "k8s example"
    And the release workflow calls k8s-deploy-release.yml "v0.1.0" deploying "k8s example"
    When I check the workflow against the units
    Then the problems are
      | problem |
      | deploy: unit other (k8s-other, namespace example-other) is no deploys line of deploy-live.yml: add "k8s-other example-other" to its deploys |
      | deploy: deploy-live.yml's deploys line "k8s example" is unit example, which is from main, not release: drop the line, or set the unit's from to release |

  Scenario: A release workflow started by anything but a dispatch with a version is named
    Given the unit "other" is from "release"
    And the deploy workflow calls k8s-deploy.yml "v0.1.0" deploying "k8s example"
    And the release workflow calls k8s-deploy-release.yml "v0.1.0" deploying "k8s-other example-other", on push
    When I check the workflow against the units
    Then the only problem starts "deploy: deploy-live.yml calls k8s-deploy-release.yml, which deploys a released version given by hand or by the engine: under on, have only"

  Scenario: The release workflow's name is the block's release_workflow
    Given the unit "other" is from "release"
    And the deploy block's release_workflow is "live.yml"
    And the deploy workflow calls k8s-deploy.yml "v0.1.0" deploying "k8s example"
    And the release workflow "live.yml" calls k8s-deploy-release.yml "v0.1.0" deploying "k8s-other example-other"
    When I check the workflow against the units
    Then there is no problem

  Scenario: A unit's from is main or release
    Given the unit "other" is from "tuesday"
    When I check the deploy block
    Then the only problem is "deploy: units.other.from must be main or release"

  Scenario: Commit pins are read too, whose version is a comment YAML drops
    Given the deploy workflow calls k8s-deploy.yml "0123456789abcdef0123456789abcdef01234567 # v0.1.0" deploying "k8s example; k8s-third example-third"
    When I check the workflow against the units
    Then the problems are
      | problem |
      | deploy: unit other (k8s-other, namespace example-other) is no deploys line of deploy.yml: add "k8s-other example-other" to its deploys |
      | deploy: deploy.yml's deploys line "k8s-third example-third" is no unit of the deploy block: add it to deploy.units, or drop the line |

  Scenario: A release workflow pinned to a commit is read
    Given the unit "other" is from "release"
    And the deploy workflow calls k8s-deploy.yml "0123456789abcdef0123456789abcdef01234567 # v0.1.0" deploying "k8s example"
    And the release workflow calls k8s-deploy-release.yml "0123456789abcdef0123456789abcdef01234567 # v0.1.0" deploying "k8s-other example-other"
    When I check the workflow against the units
    Then there is no problem
