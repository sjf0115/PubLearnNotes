---
title: "Apache Ossie and Monthly Active Users"
url: "https://www.dremio.com/blog/monthly-active-users-in-apache-ossie-why-daily-counts-fail/"
requestedUrl: "https://www.dremio.com/blog/monthly-active-users-in-apache-ossie-why-daily-counts-fail/"
author: "Alex Merced"
coverImage: "https://www.dremio.com/wp-content/uploads/2026/12/monthly-active-users-in-apache-ossie-why-daily-counts-fail.webp"
siteName: "Dremio"
publishedAt: "2026-12-28T16:47:11+00:00"
summary: "Use five activity records to test monthly active users in Apache Ossie. Compare daily distinct counts with a monthly query and catch incorrect dashboard totals."
adapter: "generic"
capturedAt: "2026-12-31T06:06:27.484Z"
conversionMethod: "defuddle"
kind: "generic/article"
language: "en-US"
---

# Apache Ossie and Monthly Active Users

Monday had two active users. Tuesday had two. How many people used the product this month? With those two numbers alone, you can defend any answer from two through four. You need to know who came back.

I'd use this question to test an Apache Ossie import before trusting the monthly active users chart. You can move a perfectly good distinct count between tools and get a bad monthly number if a dashboard adds up the daily results. Five rows will tell you which calculation the dashboard performed.

## Five events, four user-days, three people

For this example an active user is a distinct signed-in user who opened the app during a calendar period in UTC. A person can open it several times a day. We have already converted the event timestamps to UTC dates. Each row records one open. Use a scratch database with SQL support for `VALUES` and date literals.

```
CREATE TABLE app_opens AS
SELECT * FROM (VALUES
  (1, DATE '2026-12-07', 'A'),
  (2, DATE '2026-12-07', 'A'),
  (3, DATE '2026-12-07', 'B'),
  (4, DATE '2026-12-08', 'B'),
  (5, DATE '2026-12-08', 'C')
) AS t(event_id, activity_date, user_id);
```
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 122" width="820" height="122" role="img" aria-labelledby="o06-diagram-1-title o06-diagram-1-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o06-diagram-1-title">Start by reading the identifiers</title> <desc id="o06-diagram-1-desc">December 7: A, A and B → December 8: B and C → December union: A, B and C</desc> <rect x="18" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="28" y="62" font-size="15" font-weight="700" fill="#082641">December 7</text> <text x="28" y="89" font-size="13" fill="#23465b">A, A and B</text> <path d="M260 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="279" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="289" y="62" font-size="15" font-weight="700" fill="#082641">December 8</text> <text x="289" y="89" font-size="13" fill="#23465b">B and C</text> <path d="M521 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="540" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="550" y="62" font-size="15" font-weight="700" fill="#082641">December union</text> <text x="550" y="89" font-size="13" fill="#23465b">A, B and C</text></svg>

Start by reading the identifiers

User A tests whether you remove repeats inside a day. User B tests whether you remove repeats across days. User C appears once. If you omit B's second visit, daily counts add up to the monthly count by accident. That's the record I would keep if someone wanted to shrink the fixture.

## Define the metric while the user ID is still available

The following example uses the unreleased Apache Ossie (incubating) `0.3.0.dev0` specification linked below. The dataset exposes the date and the identifier. The metric counts distinct users within the group the query requests. I'd use a general name such as `active_users` so the same expression can answer a daily or monthly question.

```
version: 0.3.0.dev0
name: engagement
datasets:
  - name: opens
    source: app_opens
    fields:
      - name: activity_date
        expression: {sql: activity_date}
      - name: user_id
        expression: {sql: user_id}
    metrics:
      - name: active_users
        expression: {sql: "COUNT(DISTINCT user_id)"}
```
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 122" width="820" height="122" role="img" aria-labelledby="o06-diagram-2-title o06-diagram-2-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o06-diagram-2-title">Track what survives aggregation</title> <desc id="o06-diagram-2-desc">Event rows: Carry the user ID → Daily output: Only the count remains → Monthly query: Needs identity across days</desc> <rect x="18" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Event rows</text> <text x="28" y="89" font-size="13" fill="#23465b">Carry the user ID</text> <path d="M260 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="279" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="289" y="62" font-size="15" font-weight="700" fill="#082641">Daily output</text> <text x="289" y="89" font-size="13" fill="#23465b">Only the count remains</text> <path d="M521 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="540" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="550" y="62" font-size="15" font-weight="700" fill="#082641">Monthly query</text> <text x="550" y="89" font-size="13" fill="#23465b">Needs identity across days</text></svg>

Track what survives aggregation

Ask the consuming tool for active users by day. Then remove the day grouping and request the total for December. The following SQL gives you reference answers to compare against the tool. You can also run the queries in Dremio against a scratch table containing the five records.

```
SELECT activity_date, COUNT(DISTINCT user_id) AS daily_users
FROM app_opens
GROUP BY activity_date
ORDER BY activity_date;
```
```
SELECT COUNT(DISTINCT user_id) AS december_users
FROM app_opens
WHERE activity_date >= DATE '2026-12-01'
  AND activity_date < DATE '2027-01-01';
```

## Why does the dashboard show four?

The daily results are two and two. The monthly query returns three. If the total shows four, inspect the generated SQL for an outer sum of the daily values. You can reproduce that specific error with this query on the December fixture.

```
WITH daily AS (
  SELECT activity_date, COUNT(DISTINCT user_id) AS people
  FROM app_opens
  GROUP BY activity_date
)
SELECT SUM(people) AS active_user_days FROM daily;
```
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 122" width="820" height="122" role="img" aria-labelledby="o06-diagram-3-title o06-diagram-3-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o06-diagram-3-title">Three valid totals for different questions</title> <desc id="o06-diagram-3-desc">App opens: 5 events → Active user-days: 4 daily memberships → Monthly users: 3 distinct people</desc> <rect x="18" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="28" y="62" font-size="15" font-weight="700" fill="#082641">App opens</text> <text x="28" y="89" font-size="13" fill="#23465b">5 events</text> <path d="M260 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="279" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="289" y="62" font-size="15" font-weight="700" fill="#082641">Active user-days</text> <text x="289" y="89" font-size="13" fill="#23465b">4 daily memberships</text> <path d="M521 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="540" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="550" y="62" font-size="15" font-weight="700" fill="#082641">Monthly users</text> <text x="550" y="89" font-size="13" fill="#23465b">3 distinct people</text></svg>

Three valid totals for different questions

Four is a useful number when you want user-days of activity. Divide it by three and you get about 1.33 active days per active user for the observed month. Giving the number its own name keeps an engagement calculation from slipping into an audience report.

## Can I speed this up with a smaller table?

Keep one row per activity date and user. For this fixture, you can discard the second open by A on December 7 and still answer both distinct count questions. If you also need a breakdown by device, decide whether device belongs in the retained grain before you discard it. Adding the distinct counts from mobile and desktop creates the same problem when someone uses both.

```
WITH user_days AS (
  SELECT DISTINCT activity_date, user_id FROM app_opens
)
SELECT COUNT(*) AS user_days, COUNT(DISTINCT user_id) AS people
FROM user_days;
```
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 122" width="820" height="122" role="img" aria-labelledby="o06-diagram-4-title o06-diagram-4-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o06-diagram-4-title">Choose a reusable summary</title> <desc id="o06-diagram-4-desc">One row per user-day: Keep 4 rows → One row per day: Lose returning identities → Monthly control: Expect 3 users</desc> <rect x="18" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="28" y="62" font-size="15" font-weight="700" fill="#082641">One row per user-day</text> <text x="28" y="89" font-size="13" fill="#23465b">Keep 4 rows</text> <path d="M260 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="279" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="289" y="62" font-size="15" font-weight="700" fill="#082641">One row per day</text> <text x="289" y="89" font-size="13" fill="#23465b">Lose returning identities</text> <path d="M521 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="540" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="550" y="62" font-size="15" font-weight="700" fill="#082641">Monthly control</text> <text x="550" y="89" font-size="13" fill="#23465b">Expect 3 users</text></svg>

Choose a reusable summary

If all you have left is a daily count, reconstructing the exact monthly audience requires more information. You can retain membership in a protected dataset or evaluate a mergeable sketch if the business accepts approximation and your engine supports it. Document the precision and the merge operation separately. A scalar estimate from each day gives you no way to identify the shared users.

## Two changes I'd make before approving the chart

Move B's second visit to January 1. December should still have three distinct users and January should have one. Then put B back on December 8 and replace that visit's ID with a new user D. Both daily totals stay at two, yet the December audience rises to four.

That second test is the one I'd show the dashboard owner. The daily chart looks identical before and after the change. Only the monthly total can tell you whether the tool kept enough information to count the people who came back.

## Technical references

- [Apache Ossie (incubating) core specification, development revision de8a508](https://github.com/apache/ossie/blob/de8a50873c2a7c16e56d0167d317026aa78cbcd4/core-spec/spec.md)
- [Aggregation semantics](https://github.com/apache/ossie/blob/de8a50873c2a7c16e56d0167d317026aa78cbcd4/core-spec/relational_semantics.md)
- [Where Should a Metric Live in Apache Ossie? Dataset Scope vs. Model Scope](https://www.dremio.com/blog/where-should-a-metric-live-in-apache-ossie-dataset-scope-vs-model-scope/)
- [Testing Apache Ossie Semantic Models in CI](https://www.dremio.com/blog/testing-apache-ossie-semantic-models-in-ci/)

## Related reading

- [Apache Ossie vs. a Semantic Layer: What Travels with a Model?](https://www.dremio.com/blog/apache-ossie-vs-a-semantic-layer-what-travels-with-a-model/)
- [Apache Ossie Name Resolution: Which Status Did You Mean?](https://www.dremio.com/blog/apache-ossie-name-resolution-which-status-did-you-mean/)