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

  Scenario: k8s-image builds a push to the default branch, and keeps the digest of what it checked
    When I parse the workflow "k8s-image.yml"
    Then it builds only a push to the default branch, checks the image before it pushes it, and keeps its digest last
    Given the pushed image has the digests "ghcr.io/example/other@sha256:{b}, ghcr.io/example/app@sha256:{a}"
    When image.yml pushes the image "ghcr.io/example/app"
    Then it succeeds
    And the digest it keeps is "sha256:{a}"

  Scenario: A deploy takes the image that was built beside the checks
    Given "ci.yml" ran on the commit, by a push to "main"
    And "image.yml" ran on the commit, by a push to "main", and kept "sha256:{a}"
    And the registry keeps the image
    When the deploy asks whether the image is built
    Then it succeeds
    And the digest it takes is "sha256:{a}"
    When I parse the workflow "k8s-deploy.yml"
    Then its build job asks that only after a merge, and builds, checks and pushes only without such an image
    And both builds of a commit's image are one at a time

  Scenario Outline: A deploy builds the image itself: <why>
    Given "<workflow>" ran on the commit, by a <event> to "<branch>", and kept "<kept>"
    And the registry <keeps> the image
    When the deploy asks whether the image is built
    Then it succeeds
    And it prints "<says>"
    And the digest it takes is "none"

    Examples:
      | why                                   | workflow  | event             | branch | kept       | keeps         | says                     |
      | another branch's run kept the digest  | image.yml | push              | other  | sha256:{b} | keeps         | image.yml did not run on |
      | it was no push                        | image.yml | workflow_dispatch | main   | sha256:{b} | keeps         | image.yml did not run on |
      | another workflow's run kept a digest  | other.yml | push              | main   | sha256:{b} | keeps         | image.yml did not run on |
      | what the run kept is no digest        | image.yml | push              | main   | latest     | keeps         | which is no digest       |
      | the registry no longer has the image  | image.yml | push              | main   | sha256:{a} | does not keep | is not in the registry   |

  Scenario: A deploy builds the image itself when image.yml checked it otherwise
    Given "image.yml" ran on the commit, by a push to "main", and kept "sha256:{a}", checked by "true"
    And the registry keeps the image
    When the deploy asks whether the image is built
    Then it succeeds
    And it prints "was given another image, check or build-args"
    And the digest it takes is "none"

  Scenario: A deploy builds the image itself when image.yml failed before it kept one
    Given "image.yml" ran on the commit, by a push to "main"
    When the deploy asks whether the image is built
    Then it succeeds
    And it prints "kept no image: it is built here"
    And the digest it takes is "none"

  Scenario Outline: A released version's image the registry keeps is deployed as it is: the registry <keeps> it
    Given the registry <keeps> the image
    When the release workflow asks whether the image is kept
    Then it succeeds
    And it prints "<says>"
    And its output kept is "<kept>"
    When I parse the workflow "k8s-deploy-release.yml"
    Then its build job builds, checks and pushes only an image that is not kept

    Examples:
      | keeps         | says                                                                             | kept  |
      | keeps         | ghcr.io/example/app:v1.2.3 is kept: it is deployed as it is, and not built again | true  |
      | does not keep | ghcr.io/example/app:v1.2.3 is not kept: it is built                              | unset |

  Scenario: A push that gives no digest deploys nothing
    Given the pushed image has the digests "ghcr.io/example/other@sha256:{b}"
    When the image "ghcr.io/example/app" is pushed
    Then it fails
    And it prints "was pushed, and has no digest"

  Scenario: A deploy is recorded before it starts, with its commit and its image
    When the deploy of the unit "example" is recorded in "main"
    Then it succeeds
    And GitHub was given a deployment of the commit to "main", with the task "deploy:example" and the commit and digest in its payload
    And the record, read back, is of run 41, attempt 2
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
      | skipped   | inactive |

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

  Scenario: Going back takes the image that ran, and holds the unit before its turn comes
    Given the commit was deployed to "example" with the digest "sha256:{b}", which ended in "failure"
    And the commit was deployed to "example" with the digest "sha256:{a}", which ended in "success"
    When the units "k8s example" go back to the commit
    Then it succeeds
    And it prints "example is held from now on, by deployment 7"
    And GitHub was given a hold of "example" at the commit, with the digest "sha256:{a}"
    And the units to deploy are "example with sha256:{a} as 7"

  Scenario Outline: Going back is refused, and holds nothing: <why>
    Given the commit was deployed to "example" with the digest "sha256:{a}", which ended in "<ended>"
    And <given>
    When the units "<units>" go back to the commit
    Then it fails
    And it prints "<said>"
    And GitHub was given nothing

    Examples:
      | why                       | ended   | units                         | given                                        | said                                              |
      | it never worked there     | failure | k8s example                   | nothing else                                 | example has no deploy of                          |
      | one unit never ran it     | success | k8s example; k8s-two two      | nothing else                                 | two has no deploy of                              |
      | it isn't on main          | success | k8s example                   | the commit is on another branch              | is not a commit of main                           |
      | it is from before the end | success | k8s example                   | nobody goes back that far: "the data moved"  | the data moved                                    |
      | its image is gone         | success | k8s example                   | the registry no longer has it                | is not kept                                       |
      | no unit is on             | success | k8s example DEPLOY_EXAMPLE    | nothing else                                 | no unit that is on                                |

  Scenario: A unit that is off is left out, as a merge leaves it out
    Given the commit was deployed to "example" with the digest "sha256:{a}", which ended in "success"
    When the units "k8s-two two DEPLOY_TWO; k8s example" go back to the commit
    Then it succeeds
    And it prints "DEPLOY_TWO is not on: two is left out"
    And the units to deploy are "example with sha256:{a} as 7"

  Scenario Outline: A rollback and what was recorded after it: <after>
    A deploy reads the holds a moment before it records itself, so its record can come
    after a hold it did not see.
    Given the records of "example" are "<records>"
    When the deploy gate runs for a "workflow_dispatch", going back as 2
    Then it succeeds
    And the gate <does>
    When the deploy gate runs for a "workflow_run", asking nothing
    Then the gate <merge>

    Examples:
      | after                                    | records                       | does             | merge           |
      | nothing                                  | plain, hold                   | deploys          | does not deploy |
      | a merge that had passed the gate         | plain, hold, plain            | holds it again   | does not deploy |
      | two such merges                          | plain, hold, plain, plain     | holds it again   | does not deploy |
      | a later rollback                         | plain, hold, hold             | does not deploy  | does not deploy |
      | a later rollback, and a merge            | plain, hold, hold, plain      | does not deploy  | does not deploy |
      | an earlier rollback that held it again   | hold, hold, hold asked as 1   | holds it again   | does not deploy |
      | the end of its hold                      | plain, hold, ends up to 2     | does not deploy  | deploys         |
      | the end of an earlier hold               | hold, hold, ends up to 1      | holds it again   | does not deploy |

  Scenario Outline: The end of a hold counts from when the hold was first asked for
    Given the records of "example" are "<records>"
    When the deploy gate runs for a "workflow_dispatch", ending holds up to 2
    Then the gate <does>

    Examples:
      | records                       | does            |
      | hold, plain, hold asked as 1  | deploys         |
      | plain, plain, hold            | does not deploy |

  Scenario: A rollback that comes after a merge's record writes its hold again
    When the deploy of the unit "example" is recorded in "main", going back as 5 again
    Then it succeeds
    And GitHub was given a hold of "example" at the commit, asked for as 5
    And the deployment 5 is inactive

  Scenario: A record made whose next write fails is still marked by how the deploy ended
    Given GitHub takes 1 write, and refuses the rest
    When the deploy of the unit "example" is recorded in "main", going back as 5 again
    Then it fails
    And the record handed on is 7

  Scenario: The deploy that ends a hold says which it ended
    When the deploy of the unit "example" is recorded in "main", ending holds up to 6
    Then it succeeds
    And GitHub was given a record of "example" that ends holds up to 6

  Scenario: A run with end-hold that is run again ends nothing
    When the holds to end are read, on attempt 2
    Then it fails
    And it prints "start a new run with end_hold"

  Scenario Outline: A held unit gets nothing until the hold is ended: <who>
    Given the newest record of "example" is 7, which holds it
    When the deploy gate runs for a "<event>", <asking>
    Then it succeeds
    And the gate <does>

    Examples:
      | who                           | event             | asking                 | does            |
      | a merge                       | workflow_run      | asking nothing         | does not deploy |
      | a program, or a person's rerun | workflow_dispatch | asking nothing         | does not deploy |
      | the rollback itself           | workflow_dispatch | going back as 7        | deploys         |
      | a rollback before the newest  | workflow_dispatch | going back as 5        | does not deploy |
      | the end of the hold           | workflow_dispatch | ending holds up to 7   | deploys         |
      | an end asked for before it    | workflow_dispatch | ending holds up to 6   | does not deploy |

  Scenario: A deploy after the hold ended goes on as before
    Given the records of "example" are "hold, ends up to 1, plain"
    When the deploy gate runs for a "workflow_run", asking nothing
    Then it succeeds
    And the gate deploys

  Scenario Outline: A render that waits learns that its run is stopped: <who>
    A rollback waits behind the run whose turn it is, so one that waits on something
    has to end once a hold is asked for.
    Given the newest record of "example" is 7, which holds it
    When a render that waits asks whether its run is stopped, <asking>
    Then the exit code is <code>

    Examples:
      | who                 | asking               | code |
      | a merge             | asking nothing       | 0    |
      | the rollback itself | going back as 7      | 1    |
      | the end of the hold | ending holds up to 7 | 1    |

  Scenario: A render that waits goes on when whether it is held can't be read
    Given GitHub refuses to say what is on record
    When a render that waits asks whether its run is stopped, asking nothing
    Then it fails

  Scenario: A hold that can't be read stops the deploy
    Given GitHub refuses to say what is on record
    When the deploy gate runs for a "workflow_run", asking nothing
    Then it fails
    And the gate does not deploy

  Scenario: Going back builds nothing and waits for no checks, and a waiting rollback keeps its turn
    When I parse the workflow "k8s-deploy.yml"
    Then a run with a commit skips ready and build, and deploys what back found
    And no waiting run of a unit takes another's place

  Scenario: Going back can name the image, where a version has more than one
    Given the commit was deployed to "example" with the digest "sha256:{a}", which ended in "success"
    And the commit was deployed to "example" with the digest "sha256:{b}", which ended in "success"
    When the units "k8s example" go back to the commit
    Then the units to deploy are "example with sha256:{b} as 7"
    And the hold says its image was not chosen

  Scenario: Going back from the patched image to the one it was built from
    Given the commit was deployed to "example" with the digest "sha256:{a}", which ended in "success"
    And the commit was deployed to "example" with the digest "sha256:{b}", which ended in "success"
    When the units "k8s example" go back to the commit, with the digest "sha256:{a}"
    Then it succeeds
    And the units to deploy are "example with sha256:{a} as 7"
    And the hold says its image was chosen

  Scenario: Going back to an image that ran asks nothing of patch.yml
    Given the commit was deployed to "example" with the digest "sha256:{a}", which ended in "success"
    And the commit was deployed to "example" with the digest "sha256:{b}", which ended in "success"
    And "patch.yml", run on "main" by "schedule", built "sha256:{b}" of the commit
    And what patch.yml's runs kept can't be downloaded
    When the units "k8s example" go back to the commit, with the digest "sha256:{a}"
    Then it succeeds
    And the units to deploy are "example with sha256:{a} as 7"

  Scenario: An image only patch.yml could vouch for is refused when its run can't be read
    Given the commit was deployed to "example" with the digest "sha256:{a}", which ended in "success"
    And "patch.yml", run on "main" by "schedule", built "sha256:{b}" of the commit
    And what patch.yml's runs kept can't be downloaded
    When the units "k8s example" go back to the commit, with the digest "sha256:{b}"
    Then it fails
    And it prints "could not be read"

  Scenario: Going back to a version by the patched image nobody has run yet
    Given the commit was deployed to "example" with the digest "sha256:{a}", which ended in "success"
    And "patch.yml", run on "main" by "schedule", built "sha256:{b}" of the commit
    When the units "k8s example" go back to the commit, with the digest "sha256:{b}"
    Then it succeeds
    And the units to deploy are "example with sha256:{b} as 7"

  Scenario Outline: An image nobody vouches for is refused: <why>
    Given the commit was deployed to "example" with the digest "sha256:{a}", which ended in "<ended>"
    And "<file>", run on "<branch>" by "<event>", built "sha256:{b}" of the commit
    When the units "k8s example" <do>, with the digest "<digest>"
    Then it fails
    And it prints "<said>"
    And GitHub was given nothing

    Examples:
      | why                               | ended   | file      | branch | event             | do                                | digest     | said                            |
      | another workflow built it         | success | other.yml | main   | schedule          | go back to the commit             | sha256:{b} | and patch.yml built none such   |
      | another branch's run built it     | success | patch.yml | other  | workflow_dispatch | go back to the commit             | sha256:{b} | and patch.yml built none such   |
      | a push started the run            | success | patch.yml | main   | push              | go back to the commit             | sha256:{b} | and patch.yml built none such   |
      | the version never worked there    | failure | patch.yml | main   | schedule          | go back to the commit             | sha256:{b} | has no deploy of                |
      | it is no digest                   | success | patch.yml | main   | schedule          | go back to the commit             | latest     | is not sha256: and 64           |
      | a patch is none of patch.yml's    | success | other.yml | main   | schedule          | get the patched image of the commit | sha256:{b} | patch.yml built no            |
      | a patch is an image that ran      | success | patch.yml | main   | schedule          | get the patched image of the commit | sha256:{a} | patch.yml built no            |
      | a patch names no image            | success | patch.yml | main   | schedule          | get the patched image of the commit |            | give the digest                 |

  Scenario: A patched image is looked up like a going back, and holds nothing
    Given the commit was deployed to "example" with the digest "sha256:{a}", which ended in "success"
    And "patch.yml", run on "main" by "workflow_dispatch", built "sha256:{b}" of the commit
    When the units "k8s-two two; k8s example" get the patched image of the commit, with the digest "sha256:{b}"
    Then it succeeds
    And it prints "two never ran"
    And the units to patch are "example" with "sha256:{b}", and nothing is recorded yet

  Scenario: A unit that runs the version gets its patched image
    Given "example" was deployed so, oldest first
      | commit  | digest     | days ago | ended    | as       |
      | another | sha256:{b} | 9        | success  | a deploy |
      | it      | sha256:{a} | 2        | success  | a deploy |
      | another | sha256:{b} | 1        | inactive | a deploy |
    When the deploy gate runs for the patched image
    Then it succeeds
    And the gate deploys, to put "sha256:{a}" back if that fails

  Scenario: A unit held at the version gets its patched image too, and its render is not stopped
    Given "example" was deployed so, oldest first
      | commit | digest     | days ago | ended   | as     |
      | it     | sha256:{a} | 2        | success | a hold |
    When the deploy gate runs for the patched image
    Then the gate deploys, to put "sha256:{a}" back if that fails
    When a render of the patched image asks whether its run is stopped
    Then the exit code is 1

  Scenario Outline: A patched image does not go out: <why>
    Given "example" was deployed so, oldest first
      | commit     | digest     | days ago | ended     | as      |
      | <before>   | sha256:{a} | 3        | success   | <first> |
      | <commit>   | <digest>   | <days>   | <ended>   | <as>    |
    When the deploy gate runs for the patched image
    Then it succeeds
    And it prints "<said>"
    And the gate does not deploy

    Examples:
      | why                                 | before  | first    | commit  | digest     | days | ended       | as            | said                                     |
      | a merge came first                  | it      | a deploy | another | sha256:{a} | 1    | success     | a deploy      | it runs                                  |
      | the last deploy failed              | it      | a deploy | it      | sha256:{a} | 1    | failure     | a deploy      | what it runs is not known                |
      | a rollback waits                    | it      | a deploy | another | sha256:{a} | 1    | in_progress | a hold        | is held there                            |
      | it is held at another version       | another | a hold   | it      | sha256:{a} | 1    | success     | a deploy      | is held there                            |
      | it runs that image                  | it      | a deploy | it      | sha256:{b} | 1    | success     | a deploy      | it runs that image already               |
      | it was deployed since               | it      | a deploy | it      | sha256:{a} | -1   | success     | a deploy      | it was deployed since                    |
      | a person chose the image            | it      | a deploy | it      | sha256:{a} | 1    | success     | a chosen hold | was chosen by its digest                 |
      | one of it failed this week          | it      | a deploy | it      | sha256:{a} | 1    | success     | a put back    | failed there in the past week            |

  Scenario: A patched image may be tried again a week after one failed
    Given "example" was deployed so, oldest first
      | commit | digest     | days ago | ended   | as         |
      | it     | sha256:{a} | 8        | success | a put back |
    When the deploy gate runs for the patched image
    Then the gate deploys, to put "sha256:{a}" back if that fails

  Scenario: The record of a patched image's deploy says so
    When the deploy of the unit "example" is recorded in "main", as a patched image
    Then it succeeds
    And its payload says that the image is a patched one

  Scenario: When a patched image fails, the earlier one is put back in the same run
    When the patched image's deploy failed and the earlier one is put back
    Then it succeeds
    And the manifests have the earlier image, and GitHub was given a record of it that undoes 6 and holds nothing
    When I parse the workflow "k8s-deploy.yml"
    Then a patched image that failed is marked before the earlier one is recorded, deployed and marked, and only then

  Scenario: A digest without its commit deploys nothing, rather than main
    When ready runs for the commit, given the digest "sha256:{a}"
    Then it fails
    And it prints "digest and patch go with a commit"
