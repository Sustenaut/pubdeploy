Feature: An unplug experiment takes one thing from a staging service and always gives it back
  `pubdeploy unplug render` makes two Jobs from an experiment file: `undo`, a timer
  that undoes the cut at a fixed time, and `run`, the experiment. The scenarios run
  both programs against a stand-in for the Kubernetes API, on a clock of their own.

  Background:
    Given a staging namespace where "app" and "ingest" are running

  Rule: A cut ends as the experiment says, and what happened is held against what was expected

    Scenario Outline: A name that leads nowhere is cut in the Deployment, and given back
      Given the experiment cuts "bigquery.googleapis.com" from "ingest", <answer>, for 60 seconds
      When the experiment runs
      Then its outcome is "as expected"
      And "ingest" had "bigquery.googleapis.com" at <address> for about 60 seconds
      And nothing of the cut is left

      Examples:
        | answer  | address   |
        | refused | 127.0.0.1 |
        | silent  | 192.0.2.1 |

    Scenario: A deleted pod that comes back in time is as expected
      Given the experiment deletes the pod of "ingest", expecting it back within 30 seconds
      When the experiment runs
      Then its outcome is "as expected"
      And the pod of "ingest" was deleted once

    Scenario: A deleted pod that takes longer than expected is a finding
      Given the experiment deletes the pod of "ingest", expecting it back within 30 seconds
      And a new pod takes 50 seconds to be ready
      When the experiment runs
      Then its outcome is "not as expected"
      And it found "seconds to be back, more than 30"

    Scenario Outline: A pod that does worse than expected is a finding
      Given the experiment cuts "bigquery.googleapis.com" from "ingest", silent, for 60 seconds
      And with the cut, the pod <does>
      When the experiment runs
      Then its outcome is "not as expected"
      And it found "<found>"
      And nothing of the cut is left

      Examples:
        | does                           | found                         |
        | restarts 2 times               | the pod restarted 2 times     |
        | stops being ready              | the pod stopped being ready   |
        | stops being ready for a while  | the pod stopped being ready   |
        | never is ready                 | the pod never became ready    |

    Scenario: A copy of the app gets the cut and the requests, and the app itself isn't touched
      Given the experiment cuts "api.github.com" from a copy of "app", and sends it 3 requests
      And the copy answers 502 saying "GitHub can't be reached"
      When the experiment runs
      Then its outcome is "as expected"
      And the copy had the app's image, no label a Service looks for, and was never started again
      And the copy got 3 requests with a made-up token
      And "app" was never changed
      And nothing of the cut is left

    Scenario Outline: An answer the experiment didn't expect is a finding
      Given the experiment cuts "api.github.com" from a copy of "app", and sends it 3 requests
      And the copy answers <answer>
      When the experiment runs
      Then its outcome is "not as expected"
      And it found "<found>"

      Examples:
        | answer                                               | found                             |
        | 500 saying "GitHub"                                  | a request got 500, not 502        |
        | 502 saying "sorry"                                   | an answer didn't say 'GitHub'     |
        | nothing at all                                       | a request got no answer, not 502  |
        | 502 saying "GitHub can't be reached", after 9 seconds | a request took 9                  |

  Rule: It cuts nothing unless the way back is there and staging and live are well

    Scenario Outline: It refuses to cut when <why>
      Given the experiment cuts "bigquery.googleapis.com" from "ingest", refused, for 60 seconds
      And <why>
      When the experiment runs
      Then its outcome is "not done"
      And it says why: "<says>"
      And nothing was ever cut

      Examples:
        | why                                       | says                                           |
        | the timer's pod isn't running             | the timer that undoes the cut isn't running    |
        | the experiment starts 8 minutes late      | too little time is left before the timer       |
        | it may take 120 seconds to be back, and starts 7 minutes late | too little time is left before the timer |
        | another experiment isn't over             | another experiment isn't over: earlier         |
        | live isn't healthy                        | live isn't healthy                             |
        | staging isn't healthy                     | staging isn't healthy                          |
        | "ingest" is still rolling out             | ingest isn't fully running                     |
        | the pod of "ingest" isn't ready           | ingest isn't fully running                     |
        | "ingest" has hostAliases of its own       | ingest has hostAliases already                 |

    Scenario: A copy the cluster refuses is not a verdict on the app
      Given the experiment cuts "api.github.com" from a copy of "app", and sends it 3 requests
      And the cluster refuses new Jobs
      When the experiment runs
      Then its outcome is "not done"
      And it says why: "the copy was refused: 403 quota"

    Scenario: An experiment whose pod starts after its time does nothing
      Given the experiment cuts "bigquery.googleapis.com" from "ingest", refused, for 60 seconds
      And the experiment starts 10 minutes late
      When the program is started as "run"
      Then its outcome is "not done"
      And it says why: "it started too late"
      And nothing was ever cut

    Scenario: An experiment that is over doesn't stand in the way of the next
      Given the experiment cuts "bigquery.googleapis.com" from "ingest", refused, for 60 seconds
      And an earlier experiment is over
      When the experiment runs
      Then its outcome is "as expected"

    Scenario: A Deployment that changes between the read and the cut is read again
      Given the experiment cuts "bigquery.googleapis.com" from "ingest", refused, for 60 seconds
      And "ingest" changes right after it is read, once
      When the experiment runs
      Then its outcome is "as expected"

    Scenario: It stops as soon as live isn't healthy, and gives the cut back
      Given the experiment cuts "bigquery.googleapis.com" from "ingest", refused, for 60 seconds
      And live stops being healthy 20 seconds after the cut
      When the experiment runs
      Then its outcome is "not done"
      And it says why: "live isn't healthy, so the experiment was stopped"
      And "ingest" had "bigquery.googleapis.com" at 127.0.0.1 for about 20 seconds
      And nothing of the cut is left

    Scenario: In a namespace that isn't a staging one it does nothing
      Given the experiment cuts "bigquery.googleapis.com" from "ingest", refused, for 60 seconds
      And the namespace is "integrations"
      When the program is started as "run"
      Then its outcome is "not done"
      And it says why: "integrations is not a staging namespace"
      And nothing was ever cut

  Rule: The timer undoes the cut whatever happened to the experiment, and undoes nothing else

    Scenario Outline: The experiment dies after the cut, and the timer undoes it at its time
      Given the experiment cuts <cut>
      And the experiment has died right after the cut
      When the timer runs
      Then the cut was undone at the plan's end time
      And nothing of the cut is left

      Examples:
        | cut                                                                |
        | "bigquery.googleapis.com" from "ingest", refused, for 60 seconds   |
        | "api.github.com" from a copy of "app", and sends it 3 requests     |

    Scenario Outline: The timer goes on until the cut is gone, when the API <does>
      Given the experiment cuts "bigquery.googleapis.com" from "ingest", refused, for 60 seconds
      And the experiment has died right after the cut
      And from then on the API <does> 7 times
      When the timer runs
      Then nothing of the cut is left

      Examples:
        | does                         |
        | fails with a 500             |
        | closes without an answer     |
        | answers with half an answer  |
        | answers a conflict           |

    Scenario: What a deploy changed meanwhile stays
      Given the experiment cuts "bigquery.googleapis.com" from "ingest", refused, for 60 seconds
      And the experiment has died right after the cut
      And a deploy gives "ingest" a new image
      When the timer runs
      Then nothing of the cut is left
      And "ingest" has the new image

    Scenario Outline: A deploy that puts its own hostAliases beside the cut keeps them, and only them
      Given the experiment cuts "bigquery.googleapis.com" from "ingest", refused, for 60 seconds
      And the experiment has died right after the cut
      And a deploy adds "other.test" at <address> to the hostAliases of "ingest"
      When the timer runs
      Then "ingest" has the hostAliases "other.test" at <address> alone

      Examples:
        | address   |
        | 10.1.1.1  |
        | 127.0.0.1 |

    Scenario: A Deployment that is gone has no cut, so the timer ends
      Given the experiment cuts "bigquery.googleapis.com" from "ingest", refused, for 60 seconds
      And the experiment has died right after the cut
      And the Deployment "ingest" is deleted
      When the timer runs
      Then the timer's last line gives the result "gone"

    Scenario: Host aliases somebody else wrote are left, and said loudly
      Given the experiment cuts "bigquery.googleapis.com" from "ingest", refused, for 60 seconds
      And the experiment has died right after the cut
      And somebody writes other hostAliases to "ingest"
      When the timer runs
      Then the other hostAliases are still there
      And it says "LEFT AS IT IS"
      And the timer's last line gives the result "another's"

    Scenario: A timer with nothing to undo changes nothing
      Given the experiment cuts "bigquery.googleapis.com" from "ingest", refused, for 60 seconds
      When the timer runs
      Then nothing was ever cut

  Rule: What is applied has the way back in it

    Scenario: The manifests of one run
      Given the experiment cuts "bigquery.googleapis.com" from "ingest", refused, for 60 seconds
      When I render it for "integrations-staging" as the run "77-1"
      Then it makes the ConfigMap "unplug-77-1" and the Jobs "unplug-undo-77-1" and "unplug-run-77-1"
      And each has the run's label, and is removed a day after it ends
      And the timer has no deadline, and is started again whenever it fails
      And the experiment is tried once, and is over before the timer's time
      And both run the program from the ConfigMap as "unplug", as a user who isn't root
      And the plan in the ConfigMap is one the program accepts

    Scenario Outline: What can't be run is refused: <what>
      Given the experiment cuts "bigquery.googleapis.com" from "ingest", refused, for 60 seconds
      And its <what> is <value>
      When I render it for "<unit>" as the run "<run>"
      Then it is refused, saying "<says>"

      Examples:
        | what              | value             | unit                 | run  | says                                 |
        | seconds           | 301               | integrations-staging | 77-1 | seconds is not a whole number        |
        | unplug.host       | "a b"             | integrations-staging | 77-1 | unplug.host is no host name          |
        | unplug.answer     | "slow"            | integrations-staging | 77-1 | unplug.answer is none of             |
        | title             | " "               | integrations-staging | 77-1 | title is empty                       |
        | live              | "http://x.test/"  | integrations-staging | 77-1 | live is not an https address         |
        | unplug.namespace  | "integrations"    | integrations-staging | 77-1 | namespace, which nothing reads       |
        | requests          | {}                | integrations-staging | 77-1 | requests go with a copy              |
        | seconds           | 60                | integrations         | 77-1 | integrations is not a staging unit   |
        | seconds           | 60                | integrations-staging | A;b  | can't be a run's id                  |

    Scenario Outline: A deleted pod has no <key>, since nothing would read it
      Given the experiment deletes the pod of "ingest", expecting it back within 30 seconds
      And its <key> is <value>
      When I render it for "integrations-staging" as the run "77-1"
      Then it is refused, saying "<says>"

      Examples:
        | key                | value | says                                |
        | seconds            | 60    | seconds go with a host              |
        | expect.restarts    | 0     | restarts, which nothing reads       |
        | expect.stays_ready | true  | stays_ready, which nothing reads    |

    Scenario Outline: Requests that can't be sent as written are refused: <what>
      Given the experiment cuts "api.github.com" from a copy of "app", and sends it 3 requests
      And its requests.<what> is <value>
      When I render it for "integrations-staging" as the run "77-1"
      Then it is refused, saying "<says>"

      Examples:
        | what   | value        | says                                    |
        | path   | "no slash"   | requests.path is no path                |
        | times  | 6            | requests.times is not a whole number    |
        | every  | 1            | requests.every is not a whole number    |
        | every  | 60           | the requests don't fit in seconds       |
        | status | []           | requests.status is not a list           |
        | status | [502, "ok"]  | requests.status is not a list           |

    Scenario: A log that repeats itself stays short enough to be read whole
      When 1000 changes are logged, and then a result
      Then the log has at most 151 lines, and the result is the last

    Scenario Outline: follow exits as the experiment did
      Given the experiment's log ends with the outcome "<outcome>", after a read that failed
      When I follow it
      Then the exit code is <code>
      And each line was printed once

      Examples:
        | outcome         | code |
        | as expected     | 0    |
        | not as expected | 1    |
        | not done        | 2    |

    Scenario: follow gives up when no result comes
      Given the experiment's log never comes
      When I follow it
      Then the exit code is 2

  Rule: The workflow asks a person each time, and holds the deploy lock

    Scenario Outline: What may not run is refused before anybody is asked: <what>
      Given the environment "unplug" <asks>
      When k8s-unplug's first job runs for "<unit>", started by <event> on "<ref>"
      Then the step fails, saying "<says>"

      Examples:
        | what           | asks                   | unit         | event             | ref               | says                          |
        | a schedule     | has 1 reviewer         | shop-staging | schedule          | refs/heads/main   | only a person starts          |
        | another branch | has 1 reviewer         | shop-staging | workflow_dispatch | refs/heads/work   | runs from main                |
        | live           | has 1 reviewer         | shop         | workflow_dispatch | refs/heads/main   | 'shop' is not a staging unit  |
        | no reviewer    | has 0 reviewers        | shop-staging | workflow_dispatch | refs/heads/main   | nobody would be asked         |
        | no environment | is not there           | shop-staging | workflow_dispatch | refs/heads/main   | can't be read                 |

    Scenario: What may run goes on to the person
      Given the environment "unplug" has 1 reviewer
      When k8s-unplug's first job runs for "shop-staging", started by workflow_dispatch on "refs/heads/main"
      Then the step passes

    Scenario Outline: It waits for no deploy to live, but refuses beside one
      Given the last deploy to live is <status>
      When k8s-unplug looks at the deploys to live
      Then the step <does>

      Examples:
        | status      | does                                      |
        | completed   | passes                                    |
        | in_progress | fails, saying "a deploy to live isn't over" |
        | queued      | fails, saying "a deploy to live isn't over" |

    Scenario Outline: One approval is for one run
      When k8s-unplug's experiment job starts as attempt <attempt>
      Then the step <does>

      Examples:
        | attempt | does                                      |
        | 1       | passes                                    |
        | 2       | fails, saying "start the experiment anew" |

    Scenario: The experiment runs only once approved, under the lock the unit's deploys take
      When I read k8s-unplug.yml
      Then its jobs are may, then approved in the approval environment, then unplug
      And its unplug job takes the lock "deploy-${{ inputs.unit }}", and no run it waits for is cancelled
      And no secret reaches a job before the approval
      And refusing a re-run is the first thing its unplug job does
