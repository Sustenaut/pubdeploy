Feature: The needs a deploy block implies, and the order they are walked in
  Beside the needs it lists, a deploy block implies others: from its
  namespace, host and gate, from the bitwarden block's to_github and
  github_app, from the variables block, from each need's secret, and from the Secrets the rendered
  manifests read. They are walked each after the needs it waits for, by
  rules pubrules has and by each need's after, ties broken by id, so the
  order is the same on every run.

  Background:
    Given the example service

  Scenario: The example service's needs, and where each came from
    When I load the plan
    Then its needs are
      | id                                            | implied by                                             |
      | bitwarden.generated:example-cookie-secret     |                                                        |
      | bitwarden.secret:example-files-token          |                                                        |
      | k8s.secret:example-app-env                    |                                                        |
      | k8s.manifests:k8s/admin/network-policy.yaml   |                                                        |
      | upstream:storage                              |                                                        |
      | service.health:example                        |                                                        |
      | k8s.namespace:example                         | namespace                                              |
      | deploy.rollout:example                        | namespace                                              |
      | k8s.secrets-declared:example                  | namespace                                              |
      | dns.site:example.example.eu                   | host                                                   |
      | github.gate:example                           | gate                                                   |
      | github.secret:EXAMPLE_TOKEN                   | to_github                                              |
      | github.variable:EXAMPLE_USER                  | to_github                                              |
      | github.secret:server/SUSTENAUT_DEPLOY_SSH_KEY | to_github                                              |
      | github.deploy-settings:example                | to_github                                              |
      | github.variable:EXAMPLE_SETTING               | variables                                              |
      | k8s.secret:example-page-secrets               | secret of bitwarden.generated:example-cookie-secret, manifests |
      | k8s.secret:example-files                      | secret of bitwarden.secret:example-files-token, manifests      |

  Scenario: The walk order is the documented one
    When I load the plan
    Then the walk order is
      | id                                            |
      | bitwarden.generated:example-cookie-secret     |
      | bitwarden.secret:example-files-token          |
      | dns.site:example.example.eu                   |
      | github.deploy-settings:example                |
      | github.secret:EXAMPLE_TOKEN                   |
      | github.secret:server/SUSTENAUT_DEPLOY_SSH_KEY |
      | github.variable:EXAMPLE_SETTING               |
      | github.variable:EXAMPLE_USER                  |
      | k8s.namespace:example                         |
      | k8s.manifests:k8s/admin/network-policy.yaml   |
      | k8s.secret:example-app-env                    |
      | k8s.secret:example-files                      |
      | k8s.secret:example-page-secrets               |
      | k8s.secrets-declared:example                  |
      | upstream:storage                              |
      | github.gate:example                           |
      | deploy.rollout:example                        |
      | service.health:example                        |

  Scenario: The order does not depend on the order the needs are listed in
    Given the deploy block lists its needs the other way round
    When I load the plan
    Then the walk order is the example's

  Scenario: A Secret a need's secret fills, and the manifests read, is one need with the keys of both
    When I load the plan
    Then "k8s.secret:example-page-secrets" has the keys "cookie-secret" and the shape "oauth2-proxy-cookie" for "cookie-secret"
    And "k8s.secret:example-page-secrets" comes after "bitwarden.generated:example-cookie-secret"
    And "k8s.secret:example-page-secrets" comes after "k8s.namespace:example"

  Scenario: after is honoured
    Given the need "bitwarden.secret:example-files-token" is after "upstream:storage"
    When I load the plan
    Then "bitwarden.secret:example-files-token" comes after "upstream:storage"
    And "k8s.secret:example-files" comes after "bitwarden.secret:example-files-token"

  Scenario: Without a gate, the rollout waits for everything, and the health for the rollout
    Given the deploy block's "gate" is absent
    When I load the plan
    Then the plan has no "github.gate:example"
    And "deploy.rollout:example" comes after "upstream:storage"
    And "deploy.rollout:example" comes after "k8s.secrets-declared:example"
    And "service.health:example" comes after "deploy.rollout:example"

  Scenario: Without a host there is no dns.site, and no implied health
    Given the deploy block's "host" is absent
    And the need "service.health:example" is dropped
    When I load the plan
    Then the plan has no "dns.site:example.example.eu"
    And the plan has no "service.health:example"

  Scenario: A GitHub App's slots are needs of their own
    Given pubrules.json's bitwarden block names the app "example-app"
    When I load the plan
    Then its needs include
      | id                                     | implied by |
      | github.variable:EXAMPLE_APP_ID         | github_app |
      | github.variable:EXAMPLE_APP_INSTALLATION_ID | github_app |
      | github.secret:EXAMPLE_APP_KEY          | github_app |

  Scenario: An app's client id, when it names one, is a need of its own
    Given pubrules.json's bitwarden block names the app "example-app" and its client id
    When I load the plan
    Then its needs include
      | id                                     | implied by |
      | github.variable:EXAMPLE_APP_ID         | github_app |
      | github.variable:EXAMPLE_APP_CLIENT_ID  | github_app |
      | github.secret:EXAMPLE_APP_KEY          | github_app |

  Scenario: Without a server's setting in to_github, there is no deploy-settings need
    Given the bitwarden block's to_github sends only "EXAMPLE_TOKEN"
    When I load the plan
    Then the plan has no "github.deploy-settings:example"

  Scenario Outline: What is outside a bitwarden block of version 1 implies no GitHub need
    Given pubrules.json's bitwarden block is <bitwarden>
    And pubrules.json's secrets block is [{"from": "example-token", "to": "EXAMPLE_TOKEN", "kind": "secret"}]
    When I load the plan
    Then the plan has no "github.secret:EXAMPLE_TOKEN"
    And the plan has no "github.deploy-settings:example"

    Examples:
      | bitwarden                                                                                          |
      | absent                                                                                             |
      | {"version": 2, "to_github": [{"from": "example-token", "to": "EXAMPLE_TOKEN", "kind": "secret"}]} |

  Scenario: --namespace names the singletons and the k8s needs by another namespace
    When I load the plan for the namespace "example-two"
    Then the plan has 1 "k8s.namespace:example-two"
    And the plan has 1 "service.health:example-two"
    And the plan has no "k8s.namespace:example"

  Scenario: A Secret every reference to which is optional is no need
    When I load the plan
    Then the plan has no "k8s.secret:example-extra"

  Scenario: Without the manifests, the plan has what the block implies
    Given the overlay does not render
    When I load the plan
    Then the plan has 1 "k8s.secret:example-page-secrets"
    And the need "k8s.secret:example-page-secrets" was implied by "secret of bitwarden.generated:example-cookie-secret"

  Scenario: A variable the variables block gives a default carries it to pubsec
    Given pubrules.json's variables block gives EXAMPLE_SETTING the default "120"
    When I load the plan
    Then "github.variable:EXAMPLE_SETTING" has the params {"declared": true, "default": "120"}

  Scenario: A default may be null, or any JSON
    Given pubrules.json's variables block gives EXAMPLE_SETTING the default null
    When I load the plan
    Then "github.variable:EXAMPLE_SETTING" has the params {"declared": true, "default": null}

  Scenario: A variable without a default is declared, as before
    When I load the plan
    Then "github.variable:EXAMPLE_SETTING" has the params {"declared": true}
