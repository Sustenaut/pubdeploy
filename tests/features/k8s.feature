Feature: Services deploy to k3s through one workflow and one kustomize component
  k8s-deploy.yml waits until the workflows it requires have passed on a
  commit, builds a service's image of it, renders its overlays with it and
  sends each to the server's forced command over deploy-ssh, unless the
  default branch has moved on from that commit. The component
  k8s/components/app hardens a service's app and gives it its probes, so a
  service's own manifests hold only what is its own.

  Scenario: The component hardens the app and gives it its probes
    When I render the sample service with kustomize
    Then the Deployment "app" runs as user 1000, not root, under the runtime's seccomp profile
    And its container "app" can't gain privileges, has no capabilities and can't write its root filesystem
    And its container "app" starts on /healthz, lives on /livez and is ready on /healthz, on the port "http"
    And the Deployment "app" keeps its own fsGroup

  Scenario: The component leaves every other Deployment alone
    When I render the sample service with kustomize
    Then the Deployment "proxy" has no securityContext and no probes

  Scenario: A service's own patch wins over the component
    When I render the sample service with kustomize
    Then the Deployment "app" mounts its service account token

  Scenario: k8s-deploy pushes the image it checked, and deploys only to a server it is given
    When I parse the workflow "k8s-deploy.yml"
    Then its build job builds with docker-build, runs the check, then pushes to ghcr.io
    And its deploy job runs once per unit, in the environment the caller names, one run at a time per unit
    And it deploys only when SUSTENAUT_SERVER is set and the unit's variable, if any, is on
    And it deploys with deploy-ssh, the unit as the command and the rendered manifests as input, over the tailnet

  Scenario: k8s-deploy deploys a commit only after the workflows it requires passed on it
    When I parse the workflow "k8s-deploy.yml"
    Then its ready job runs for a workflow_run only when that run passed on a push to the default branch
    And its build and deploy jobs need ready, and check out, tag and deploy the commit ready gives
    And its ready job may read the repository's runs, and waits for ci and, where there is one, integrations

  Scenario: ready gives the commit once every workflow it requires passed on it
    Given the repository's workflows are "ci, integrations, deploy"
    And on the commit "ci" passed and "integrations" passed
    When ready runs for the commit
    Then it succeeds
    And it prints "ci passed on"
    And it prints "integrations passed on"
    And ready gives the commit

  Scenario: ready waits for a workflow still running
    Given the repository's workflows are "ci, integrations, deploy"
    And on the commit "ci" is running and "integrations" passed
    And then "ci" passed and "integrations" passed
    When ready runs for the commit
    Then it succeeds
    And it prints "Waiting for ci on"
    And ready gives the commit

  Scenario: ready fails, naming the workflow, when one did not pass
    Given the repository's workflows are "ci, integrations, deploy"
    And on the commit "ci" failed and "integrations" passed
    When ready runs for the commit
    Then it fails
    And it prints "ci did not pass on"
    And it prints "(failure): nothing deploys"
    And ready gives no commit

  Scenario: ready skips an optional workflow the repository lacks, and fails on a required one
    Given the repository's workflows are "ci, deploy"
    And on the commit "ci" passed and "integrations" passed
    When ready runs for the commit
    Then it succeeds
    And it prints "has no workflow named integrations, so it is not waited for"
    When ready runs for the commit, requiring "ci lint"
    Then it fails
    And it prints "require: example/service has no workflow named lint"

  Scenario: ready fails when a workflow it requires never ran on the commit
    Given the repository's workflows are "ci, integrations, deploy"
    And on the commit only "integrations" passed
    When ready runs for the commit
    Then it fails
    And it prints "ci has not run on a push of"

  Scenario: A commit the default branch has moved on from is not deployed, unless by hand
    Given the default branch has moved on from the commit
    When the deploy gate runs for a "workflow_run"
    Then it succeeds
    And it prints "has moved on from"
    And the gate does not deploy
    When the deploy gate runs for a "workflow_dispatch"
    Then it succeeds
    And the gate deploys

  Scenario: The image is deployed by the digest its push gave
    Given the pushed image has the digests "ghcr.io/example/other@sha256:{b}, ghcr.io/example/app@sha256:{a}"
    When the image "ghcr.io/example/app" is pushed
    Then it succeeds
    And the push gives the digest "sha256:{a}"
    When I parse the workflow "k8s-deploy.yml"
    Then its deploy job sets the image to the commit's tag and that digest, and looks for both in what it rendered

  Scenario: A push that gives no digest deploys nothing
    Given the pushed image has the digests "ghcr.io/example/other@sha256:{b}"
    When the image "ghcr.io/example/app" is pushed
    Then it fails
    And it prints "was pushed, and has no digest"

  Scenario: A deploy is recorded before it starts, with its commit and its image
    When the deploy of the unit "example" is recorded in "main"
    Then it succeeds
    And GitHub was given a deployment of the commit to "main", with the task "deploy:example" and the commit and digest in its payload
    And the deployment's states are "in_progress"

  Scenario Outline: The record says how the deploy ended, and leaves the earlier ones as they were
    When the recorded deploy ends in "<outcome>"
    Then it succeeds
    And the deployment's states are "<state>", none making an earlier one inactive

    Examples:
      | outcome   | state   |
      | success   | success |
      | failure   | failure |
      | cancelled | failure |

  Scenario: GitHub that refuses the record's end is asked again
    Given GitHub refuses the next 2 writes
    When the recorded deploy ends in "success"
    Then it succeeds
    And the deployment's states are "success", none making an earlier one inactive

  Scenario: An end GitHub never takes is said
    Given GitHub refuses the next 9 writes
    When the recorded deploy ends in "success"
    Then it fails
    And it prints "stays in progress"

  Scenario Outline: The records of released versions are not this workflow's to write
    When ready runs for the commit, recording in "<record>"
    Then it fails
    And it prints "record: live holds released versions"

    Examples:
      | record |
      | live   |
      | Live   |

  Scenario: Only a deploy that happens is recorded
    When I parse the workflow "k8s-deploy.yml"
    Then its deploy job records after the gate and before the deploy, and only when the gate deploys
    And it marks the record however the deploy ends
