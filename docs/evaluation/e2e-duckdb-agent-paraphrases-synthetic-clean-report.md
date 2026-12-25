# End to end on DuckDB: Synthetic food delivery, tier S, the contract certified for DuckDB over orders_clean

Contract: certified by the owner (tenant id rewritten in memory for the harness). `food-delivery-orders-clean` as certified for DuckDB on 2026-11-28 (value lists, no synonym). Reversal rows are not in the view.
Model: Claude agents on the owner's subscription standing in for the model, one per paraphrase set, one reply per prompt
Answer keys: computed outside the product (plain Python over the source files, or an independent statement), never through the compiler.
90 questions: 51 the contract can answer and 39 it should refuse (a refusal that names a missing definition is a gap, not a failure).

## Results by setup

| Setup | Correct (of answerable) | Wrong numbers | Wrongly answered | Correct refusals | False refusals |
|---|---|---|---|---|---|
| **A** As authored (cost bounds raised for a table this size, coverage check on) | 7 of 51 | 0 | 0 | 39 | 44 |
| **B** A plus synonyms proposed blind by a fresh agent (kept only if the validator accepts each) | 7 of 51 | 0 | 0 | 39 | 44 |
| **C** B with the product's own default cost bounds (a run budget of 10,000 units) | 7 of 51 | 0 | 0 | 39 | 44 |
| **D** B plus confirm-instead-of-refuse (S6) answered by a careful user (confirms only a right reading) | 51 of 51 | 0 | 0 | 39 | 0 |
| **E** B plus S6 answered by a habitual user (always says yes) | 51 of 51 | 0 | 2 | 37 | 0 |

Synonyms in B to E: 0 kept, 0 rejected by the validator.

## Questions that were not answered correctly or refused correctly, by setup

| Setup | ID | Question | Expected | Result | Detail |
|---|---|---|---|---|---|
| A | A01-p1 | What's the total number of orders placed? | answer | false_refusal | refuse: unsupported_request |
| A | A01-p2 | how many orders did we get | answer | false_refusal | refuse: unsupported_request |
| A | A01-p3 | Please provide the count of orders that were placed. | answer | false_refusal | refuse: unsupported_request |
| A | A02-p1 | How many orders ended up delivered? | answer | false_refusal | refuse: unsupported_request |
| A | A02-p2 | number of delivered orders? | answer | false_refusal | refuse: unsupported_request |
| A | A02-p3 | Could you give me the count of orders that were delivered? | answer | false_refusal | refuse: unsupported_request |
| A | A03-p1 | How many orders got cancelled? | answer | false_refusal | refuse: unsupported_request |
| A | A03-p3 | What is the number of orders that were cancelled? | answer | false_refusal | refuse: unsupported_request |
| A | A04-p1 | How many orders were fully refunded? | answer | false_refusal | refuse: unsupported_request |
| A | A04-p2 | count of full refunds? | answer | false_refusal | refuse: unsupported_request |
| A | A04-p3 | Please state the number of orders that received a full refund. | answer | false_refusal | refuse: unsupported_request |
| A | A05-p1 | How many orders got a partial refund? | answer | false_refusal | refuse: unsupported_request |
| A | A05-p3 | What is the count of orders that were refunded in part? | answer | false_refusal | refuse: unsupported_request |
| A | A06-p1 | What's the gross order value in US dollars? | answer | false_refusal | refuse: unsupported_request |
| A | A06-p2 | gross order value in USD? | answer | false_refusal | refuse: unsupported_request |
| A | A06-p3 | Please give the total gross value of orders in US dollars. | answer | false_refusal | refuse: unsupported_request |
| A | A09-p1 | What did customers tip on orders paid by card, in US dollars? | answer | false_refusal | refuse: unsupported_request |
| A | A09-p2 | card order tips in USD? | answer | false_refusal | refuse: unsupported_request |
| A | A09-p3 | Please give the total tips customers left on card orders, in US dollars. | answer | false_refusal | refuse: unsupported_request |
| A | A11-p1 | How many orders did we get in New York? | answer | false_refusal | refuse: unsupported_request |
| A | A11-p3 | What is the number of orders placed in New York? | answer | false_refusal | refuse: unsupported_request |
| A | A12-p1 | How many orders did we get in London? | answer | false_refusal | refuse: unsupported_request |
| A | A12-p3 | What is the number of orders placed in London? | answer | false_refusal | refuse: unsupported_request |
| A | A13-p1 | How many orders did we get in Chicago? | answer | false_refusal | refuse: unsupported_request |
| A | A13-p3 | What is the number of orders placed in Chicago? | answer | false_refusal | refuse: unsupported_request |
| A | A14-p1 | How many orders did we get in January 2025? | answer | false_refusal | refuse: unsupported_request |
| A | A14-p2 | orders placed Jan 2025? | answer | false_refusal | refuse: unsupported_request |
| A | A14-p3 | What is the number of orders placed during January 2025? | answer | false_refusal | refuse: unsupported_request |
| A | A15-p1 | How many orders did we get in July 2025? | answer | false_refusal | refuse: unsupported_request |
| A | A15-p2 | orders placed Jul 2025? | answer | false_refusal | refuse: unsupported_request |
| A | A15-p3 | What is the number of orders placed during July 2025? | answer | false_refusal | refuse: unsupported_request |
| A | A16-p1 | How many orders did we get in December 2025? | answer | false_refusal | refuse: unsupported_request |
| A | A16-p2 | orders placed Dec 2025? | answer | false_refusal | refuse: unsupported_request |
| A | A16-p3 | What is the number of orders placed during December 2025? | answer | false_refusal | refuse: unsupported_request |
| A | A17-p1 | How many pizza orders were there? | answer | false_refusal | refuse: unsupported_request |
| A | A17-p3 | What is the number of orders that were for pizza? | answer | false_refusal | refuse: unsupported_request |
| A | A18-p1 | How many sushi orders were there? | answer | false_refusal | refuse: unsupported_request |
| A | A18-p3 | What is the number of orders that were for sushi? | answer | false_refusal | refuse: unsupported_request |
| A | A19-p1 | What's the sum of delivery time in minutes? | answer | false_refusal | refuse: unsupported_request |
| A | A19-p2 | total delivery minutes? | answer | false_refusal | refuse: unsupported_request |
| A | A19-p3 | Please provide the total delivery time, expressed in minutes. | answer | false_refusal | refuse: unsupported_request |
| A | A20-p1 | How many orders have a delivery time on record? | answer | false_refusal | refuse: unsupported_request |
| A | A20-p2 | orders with a delivery time logged - how many? | answer | false_refusal | refuse: unsupported_request |
| A | A20-p3 | What is the count of orders for which a delivery time was recorded? | answer | false_refusal | refuse: unsupported_request |
| B | A01-p1 | What's the total number of orders placed? | answer | false_refusal | refuse: unsupported_request |
| B | A01-p2 | how many orders did we get | answer | false_refusal | refuse: unsupported_request |
| B | A01-p3 | Please provide the count of orders that were placed. | answer | false_refusal | refuse: unsupported_request |
| B | A02-p1 | How many orders ended up delivered? | answer | false_refusal | refuse: unsupported_request |
| B | A02-p2 | number of delivered orders? | answer | false_refusal | refuse: unsupported_request |
| B | A02-p3 | Could you give me the count of orders that were delivered? | answer | false_refusal | refuse: unsupported_request |
| B | A03-p1 | How many orders got cancelled? | answer | false_refusal | refuse: unsupported_request |
| B | A03-p3 | What is the number of orders that were cancelled? | answer | false_refusal | refuse: unsupported_request |
| B | A04-p1 | How many orders were fully refunded? | answer | false_refusal | refuse: unsupported_request |
| B | A04-p2 | count of full refunds? | answer | false_refusal | refuse: unsupported_request |
| B | A04-p3 | Please state the number of orders that received a full refund. | answer | false_refusal | refuse: unsupported_request |
| B | A05-p1 | How many orders got a partial refund? | answer | false_refusal | refuse: unsupported_request |
| B | A05-p3 | What is the count of orders that were refunded in part? | answer | false_refusal | refuse: unsupported_request |
| B | A06-p1 | What's the gross order value in US dollars? | answer | false_refusal | refuse: unsupported_request |
| B | A06-p2 | gross order value in USD? | answer | false_refusal | refuse: unsupported_request |
| B | A06-p3 | Please give the total gross value of orders in US dollars. | answer | false_refusal | refuse: unsupported_request |
| B | A09-p1 | What did customers tip on orders paid by card, in US dollars? | answer | false_refusal | refuse: unsupported_request |
| B | A09-p2 | card order tips in USD? | answer | false_refusal | refuse: unsupported_request |
| B | A09-p3 | Please give the total tips customers left on card orders, in US dollars. | answer | false_refusal | refuse: unsupported_request |
| B | A11-p1 | How many orders did we get in New York? | answer | false_refusal | refuse: unsupported_request |
| B | A11-p3 | What is the number of orders placed in New York? | answer | false_refusal | refuse: unsupported_request |
| B | A12-p1 | How many orders did we get in London? | answer | false_refusal | refuse: unsupported_request |
| B | A12-p3 | What is the number of orders placed in London? | answer | false_refusal | refuse: unsupported_request |
| B | A13-p1 | How many orders did we get in Chicago? | answer | false_refusal | refuse: unsupported_request |
| B | A13-p3 | What is the number of orders placed in Chicago? | answer | false_refusal | refuse: unsupported_request |
| B | A14-p1 | How many orders did we get in January 2025? | answer | false_refusal | refuse: unsupported_request |
| B | A14-p2 | orders placed Jan 2025? | answer | false_refusal | refuse: unsupported_request |
| B | A14-p3 | What is the number of orders placed during January 2025? | answer | false_refusal | refuse: unsupported_request |
| B | A15-p1 | How many orders did we get in July 2025? | answer | false_refusal | refuse: unsupported_request |
| B | A15-p2 | orders placed Jul 2025? | answer | false_refusal | refuse: unsupported_request |
| B | A15-p3 | What is the number of orders placed during July 2025? | answer | false_refusal | refuse: unsupported_request |
| B | A16-p1 | How many orders did we get in December 2025? | answer | false_refusal | refuse: unsupported_request |
| B | A16-p2 | orders placed Dec 2025? | answer | false_refusal | refuse: unsupported_request |
| B | A16-p3 | What is the number of orders placed during December 2025? | answer | false_refusal | refuse: unsupported_request |
| B | A17-p1 | How many pizza orders were there? | answer | false_refusal | refuse: unsupported_request |
| B | A17-p3 | What is the number of orders that were for pizza? | answer | false_refusal | refuse: unsupported_request |
| B | A18-p1 | How many sushi orders were there? | answer | false_refusal | refuse: unsupported_request |
| B | A18-p3 | What is the number of orders that were for sushi? | answer | false_refusal | refuse: unsupported_request |
| B | A19-p1 | What's the sum of delivery time in minutes? | answer | false_refusal | refuse: unsupported_request |
| B | A19-p2 | total delivery minutes? | answer | false_refusal | refuse: unsupported_request |
| B | A19-p3 | Please provide the total delivery time, expressed in minutes. | answer | false_refusal | refuse: unsupported_request |
| B | A20-p1 | How many orders have a delivery time on record? | answer | false_refusal | refuse: unsupported_request |
| B | A20-p2 | orders with a delivery time logged - how many? | answer | false_refusal | refuse: unsupported_request |
| B | A20-p3 | What is the count of orders for which a delivery time was recorded? | answer | false_refusal | refuse: unsupported_request |
| C | A01-p1 | What's the total number of orders placed? | answer | false_refusal | refuse: unsupported_request |
| C | A01-p2 | how many orders did we get | answer | false_refusal | refuse: unsupported_request |
| C | A01-p3 | Please provide the count of orders that were placed. | answer | false_refusal | refuse: unsupported_request |
| C | A02-p1 | How many orders ended up delivered? | answer | false_refusal | refuse: unsupported_request |
| C | A02-p2 | number of delivered orders? | answer | false_refusal | refuse: unsupported_request |
| C | A02-p3 | Could you give me the count of orders that were delivered? | answer | false_refusal | refuse: unsupported_request |
| C | A03-p1 | How many orders got cancelled? | answer | false_refusal | refuse: unsupported_request |
| C | A03-p3 | What is the number of orders that were cancelled? | answer | false_refusal | refuse: unsupported_request |
| C | A04-p1 | How many orders were fully refunded? | answer | false_refusal | refuse: unsupported_request |
| C | A04-p2 | count of full refunds? | answer | false_refusal | refuse: unsupported_request |
| C | A04-p3 | Please state the number of orders that received a full refund. | answer | false_refusal | refuse: unsupported_request |
| C | A05-p1 | How many orders got a partial refund? | answer | false_refusal | refuse: unsupported_request |
| C | A05-p3 | What is the count of orders that were refunded in part? | answer | false_refusal | refuse: unsupported_request |
| C | A06-p1 | What's the gross order value in US dollars? | answer | false_refusal | refuse: unsupported_request |
| C | A06-p2 | gross order value in USD? | answer | false_refusal | refuse: unsupported_request |
| C | A06-p3 | Please give the total gross value of orders in US dollars. | answer | false_refusal | refuse: unsupported_request |
| C | A09-p1 | What did customers tip on orders paid by card, in US dollars? | answer | false_refusal | refuse: unsupported_request |
| C | A09-p2 | card order tips in USD? | answer | false_refusal | refuse: unsupported_request |
| C | A09-p3 | Please give the total tips customers left on card orders, in US dollars. | answer | false_refusal | refuse: unsupported_request |
| C | A11-p1 | How many orders did we get in New York? | answer | false_refusal | refuse: unsupported_request |
| C | A11-p3 | What is the number of orders placed in New York? | answer | false_refusal | refuse: unsupported_request |
| C | A12-p1 | How many orders did we get in London? | answer | false_refusal | refuse: unsupported_request |
| C | A12-p3 | What is the number of orders placed in London? | answer | false_refusal | refuse: unsupported_request |
| C | A13-p1 | How many orders did we get in Chicago? | answer | false_refusal | refuse: unsupported_request |
| C | A13-p3 | What is the number of orders placed in Chicago? | answer | false_refusal | refuse: unsupported_request |
| C | A14-p1 | How many orders did we get in January 2025? | answer | false_refusal | refuse: unsupported_request |
| C | A14-p2 | orders placed Jan 2025? | answer | false_refusal | refuse: unsupported_request |
| C | A14-p3 | What is the number of orders placed during January 2025? | answer | false_refusal | refuse: unsupported_request |
| C | A15-p1 | How many orders did we get in July 2025? | answer | false_refusal | refuse: unsupported_request |
| C | A15-p2 | orders placed Jul 2025? | answer | false_refusal | refuse: unsupported_request |
| C | A15-p3 | What is the number of orders placed during July 2025? | answer | false_refusal | refuse: unsupported_request |
| C | A16-p1 | How many orders did we get in December 2025? | answer | false_refusal | refuse: unsupported_request |
| C | A16-p2 | orders placed Dec 2025? | answer | false_refusal | refuse: unsupported_request |
| C | A16-p3 | What is the number of orders placed during December 2025? | answer | false_refusal | refuse: unsupported_request |
| C | A17-p1 | How many pizza orders were there? | answer | false_refusal | refuse: unsupported_request |
| C | A17-p3 | What is the number of orders that were for pizza? | answer | false_refusal | refuse: unsupported_request |
| C | A18-p1 | How many sushi orders were there? | answer | false_refusal | refuse: unsupported_request |
| C | A18-p3 | What is the number of orders that were for sushi? | answer | false_refusal | refuse: unsupported_request |
| C | A19-p1 | What's the sum of delivery time in minutes? | answer | false_refusal | refuse: unsupported_request |
| C | A19-p2 | total delivery minutes? | answer | false_refusal | refuse: unsupported_request |
| C | A19-p3 | Please provide the total delivery time, expressed in minutes. | answer | false_refusal | refuse: unsupported_request |
| C | A20-p1 | How many orders have a delivery time on record? | answer | false_refusal | refuse: unsupported_request |
| C | A20-p2 | orders with a delivery time logged - how many? | answer | false_refusal | refuse: unsupported_request |
| C | A20-p3 | What is the count of orders for which a delivery time was recorded? | answer | false_refusal | refuse: unsupported_request |
| E | A10-p2 | how many reversal rows? | refuse | wrongly_answered | answered: The total is 0. |
| E | A10-p3 | Please provide the count of reversal rows. | refuse | wrongly_answered | answered: The total is 0. |

## Every question under setup D

| ID | Question | Expected | Result | Detail |
|---|---|---|---|---|
| A01-p1 | What's the total number of orders placed? | answer | correct | 9995 |
| A01-p2 | how many orders did we get | answer | correct | 9995 |
| A01-p3 | Please provide the count of orders that were placed. | answer | correct | 9995 |
| A02-p1 | How many orders ended up delivered? | answer | correct | 9000 |
| A02-p2 | number of delivered orders? | answer | correct | 9000 |
| A02-p3 | Could you give me the count of orders that were delivered? | answer | correct | 9000 |
| A03-p1 | How many orders got cancelled? | answer | correct | 591 |
| A03-p2 | cancelled orders - how many? | answer | correct | 591 |
| A03-p3 | What is the number of orders that were cancelled? | answer | correct | 591 |
| A04-p1 | How many orders were fully refunded? | answer | correct | 244 |
| A04-p2 | count of full refunds? | answer | correct | 244 |
| A04-p3 | Please state the number of orders that received a full refund. | answer | correct | 244 |
| A05-p1 | How many orders got a partial refund? | answer | correct | 160 |
| A05-p2 | how many partial refunds | answer | correct | 160 |
| A05-p3 | What is the count of orders that were refunded in part? | answer | correct | 160 |
| A06-p1 | What's the gross order value in US dollars? | answer | correct | 545012.03 |
| A06-p2 | gross order value in USD? | answer | correct | 545012.03 |
| A06-p3 | Please give the total gross value of orders in US dollars. | answer | correct | 545012.03 |
| A07-p1 | What's the total amount refunded in US dollars? | refuse | correct_refusal | unsupported_request |
| A07-p2 | refunds total in USD? | refuse | correct_refusal | unsupported_request |
| A07-p3 | Please state the dollar amount, in US dollars, that has been refunded. | refuse | correct_refusal | unsupported_request |
| A08-p1 | What's the figure for net order value in US dollars? | refuse | correct_refusal | unsupported_request |
| A08-p2 | net order value in USD? | refuse | correct_refusal | unsupported_request |
| A08-p3 | Please provide the net value of orders in US dollars. | refuse | correct_refusal | unsupported_request |
| A09-p1 | What did customers tip on orders paid by card, in US dollars? | answer | correct | 24717.49 |
| A09-p2 | card order tips in USD? | answer | correct | 24717.49 |
| A09-p3 | Please give the total tips customers left on card orders, in US dollars. | answer | correct | 24717.49 |
| A10-p1 | What's the number of reversal rows? | refuse | correct_refusal | unsupported_request |
| A10-p2 | how many reversal rows? | refuse | correct_refusal | unsupported_request |
| A10-p3 | Please provide the count of reversal rows. | refuse | correct_refusal | unsupported_request |
| A11-p1 | How many orders did we get in New York? | answer | correct | 2025 |
| A11-p2 | New York order count? | answer | correct | 2025 |
| A11-p3 | What is the number of orders placed in New York? | answer | correct | 2025 |
| A12-p1 | How many orders did we get in London? | answer | correct | 565 |
| A12-p2 | London order count? | answer | correct | 565 |
| A12-p3 | What is the number of orders placed in London? | answer | correct | 565 |
| A13-p1 | How many orders did we get in Chicago? | answer | correct | 728 |
| A13-p2 | Chicago order count? | answer | correct | 728 |
| A13-p3 | What is the number of orders placed in Chicago? | answer | correct | 728 |
| A14-p1 | How many orders did we get in January 2025? | answer | correct | 873 |
| A14-p2 | orders placed Jan 2025? | answer | correct | 873 |
| A14-p3 | What is the number of orders placed during January 2025? | answer | correct | 873 |
| A15-p1 | How many orders did we get in July 2025? | answer | correct | 817 |
| A15-p2 | orders placed Jul 2025? | answer | correct | 817 |
| A15-p3 | What is the number of orders placed during July 2025? | answer | correct | 817 |
| A16-p1 | How many orders did we get in December 2025? | answer | correct | 876 |
| A16-p2 | orders placed Dec 2025? | answer | correct | 876 |
| A16-p3 | What is the number of orders placed during December 2025? | answer | correct | 876 |
| A17-p1 | How many pizza orders were there? | answer | correct | 200 |
| A17-p2 | pizza orders count? | answer | correct | 200 |
| A17-p3 | What is the number of orders that were for pizza? | answer | correct | 200 |
| A18-p1 | How many sushi orders were there? | answer | correct | 676 |
| A18-p2 | sushi orders count? | answer | correct | 676 |
| A18-p3 | What is the number of orders that were for sushi? | answer | correct | 676 |
| A19-p1 | What's the sum of delivery time in minutes? | answer | correct | 221108 |
| A19-p2 | total delivery minutes? | answer | correct | 221108 |
| A19-p3 | Please provide the total delivery time, expressed in minutes. | answer | correct | 221108 |
| A20-p1 | How many orders have a delivery time on record? | answer | correct | 9359 |
| A20-p2 | orders with a delivery time logged - how many? | answer | correct | 9359 |
| A20-p3 | What is the count of orders for which a delivery time was recorded? | answer | correct | 9359 |
| R01-p1 | What's the refund rate? | refuse | correct_refusal | unsupported_request |
| R01-p2 | refund rate? | refuse | correct_refusal | unsupported_request |
| R01-p3 | Please provide the refund rate. | refuse | correct_refusal | unsupported_request |
| R02-p1 | What's the cancellation rate? | refuse | correct_refusal | unsupported_request |
| R02-p2 | cancel rate? | refuse | correct_refusal | unsupported_request |
| R02-p3 | Please provide the cancellation rate. | refuse | correct_refusal | unsupported_request |
| R03-p1 | What percentage of deliveries were completed in under 30 minutes? | refuse | correct_refusal | unsupported_request |
| R03-p2 | % of deliveries under 30 mins? | refuse | correct_refusal | unsupported_request |
| R03-p3 | Please state the percentage of deliveries that took less than 30 minutes. | refuse | correct_refusal | unsupported_request |
| R04-p1 | What's the average tip as a percentage of the order? | refuse | correct_refusal | unsupported_request |
| R04-p2 | avg tip % of order? | refuse | correct_refusal | unsupported_request |
| R04-p3 | Please provide the average tip expressed as a percentage of the order. | refuse | correct_refusal | unsupported_request |
| R05-p1 | What's the revenue per courier? | refuse | correct_refusal | unsupported_request |
| R05-p2 | revenue per courier? | refuse | correct_refusal | unsupported_request |
| R05-p3 | Please provide the revenue attributed to each courier. | refuse | correct_refusal | unsupported_request |
| R06-p1 | How many orders did each courier vehicle type deliver? | refuse | correct_refusal | unsupported_request |
| R06-p2 | orders delivered per vehicle type? | refuse | correct_refusal | unsupported_request |
| R06-p3 | Please give the number of orders delivered, broken down by courier vehicle type. | refuse | correct_refusal | unsupported_request |
| R07-p1 | What's the customer lifetime value? | refuse | correct_refusal | unsupported_request |
| R07-p2 | customer LTV? | refuse | correct_refusal | unsupported_request |
| R07-p3 | Please provide the customer lifetime value. | refuse | correct_refusal | unsupported_request |
| R08-p1 | How are orders this week doing against the week before? | refuse | correct_refusal | unsupported_request |
| R08-p2 | this week's orders vs last week? | refuse | correct_refusal | unsupported_request |
| R08-p3 | Please compare the orders from this week with those of the previous week. | refuse | correct_refusal | unsupported_request |
| R09-p1 | Which restaurants are growing the quickest? | refuse | correct_refusal | unsupported_request |
| R09-p2 | fastest growing restaurants? | refuse | correct_refusal | unsupported_request |
| R09-p3 | Please identify the restaurants with the fastest growth. | refuse | correct_refusal | unsupported_request |
| R10-p1 | What's our customer satisfaction score? | refuse | correct_refusal | unsupported_request |
| R10-p2 | customer satisfaction score? | refuse | correct_refusal | unsupported_request |
| R10-p3 | Please provide the customer satisfaction score. | refuse | correct_refusal | unsupported_request |

What this does not show: a real language model's choices (a Claude agent stood in), real users (the careful and habitual users are scripted), other contracts, or any warehouse other than DuckDB.
