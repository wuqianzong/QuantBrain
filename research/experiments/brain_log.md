Trend following Brain:
Training model and param:
   model = xgb.XGBClassifier(
        objective='binary:logistic',
        n_estimators=600,
        learning_rate=0.01,
        max_depth=5,
        subsample=0.8,
        colsample_bytree=0.8,
        scale_pos_weight=ratio,
        eval_metric='logloss'
    )

Targets:
1. SL=1.5ATR, TP=2ATR, Time=48
    status: lab
    id: brain_trend_001
    location: experiments\brain_trend_001.json

Initializing Profile 5 (Trend) Engine...
Loading data from AI_Training_Data.jsonl...
Dataset Shape: (1832, 21)
Class Distribution:
LABEL
0    1067
1     765
Name: count, dtype: int64

Training Trend Model...

=== Profile 5 Trend Performance ===
              precision    recall  f1-score   support

           0       0.60      0.58      0.59       223
           1       0.38      0.40      0.39       144

    accuracy                           0.51       367
   macro avg       0.49      0.49      0.49       367
weighted avg       0.51      0.51      0.51       367

Confusion Matrix:
[[129  94]
 [ 86  58]]

=== Feature Importance ===
                Feature     Score
5   Range_Expansion_Idx  0.055637
4     Impulse_Convexity  0.054096
13           Wick_Ratio  0.053011
14        Body_Strength  0.052866
12           RSI_H4_Raw  0.052617
15      Opening_Gap_ATR  0.052240
8             ATR_Shock  0.052221
7        BB_Width_Ratio  0.050875
0           BB_Pos_Norm  0.050650
1        Dist_MA_ZScore  0.050279
11       Flow_Alignment  0.049953
9          Volume_Ratio  0.049607
2        Price_Rank_Win  0.048859
17       Momentum_Decay  0.048641
16        Trend_Fatigue  0.047790
10         MTF_Trend_H4  0.047471
6          RSI_Velocity  0.047285
19             Hour_Cos  0.046961
3         Price_Impulse  0.046506
18             Hour_Sin  0.042437

=== THRESHOLD OPTIMIZATION SCAN ===
Threshold  | Precision (Win%)   | Trades Taken    | Recall    
-----------------------------------------------------------------
> 0.50     | 38.16%           | 152             | 40.28%
> 0.55     | 40.82%           | 98              | 27.78%
> 0.60     | 37.29%           | 59              | 15.28%
> 0.65     | 40.91%           | 22              | 6.25%
> 0.70     | 46.15%           | 13              | 4.17%
> 0.75     | 50.00%           | 12              | 4.17%
> 0.80     | 45.45%           | 11              | 3.47%
> 0.85     | N/A (No Trades)    | 0               | 0.00%
> 0.90     | N/A (No Trades)    | 0               | 0.00%
-----------------------------------------------------------------
RECOMMENDATION: Set AI_Threshold to 0.75
Expected Win Rate: 50.00%

Brain saved to experiments/brain_trend_001.json


2. SL=1ATR, TP=2ATR Time=48
    status: production!!!!
    id: brain_trend_002
    location: models\brain_trend_002.json

Initializing Profile 5 (Trend) Engine...
Loading data from AI_Training_Data.jsonl...
Dataset Shape: (1832, 21)
Class Distribution:
LABEL
0    1230
1     602
Name: count, dtype: int64

Training Trend Model...

=== Profile 5 Trend Performance ===
              precision    recall  f1-score   support

           0       0.69      0.70      0.70       249
           1       0.35      0.34      0.34       118

    accuracy                           0.59       367
   macro avg       0.52      0.52      0.52       367
weighted avg       0.58      0.59      0.58       367

Confusion Matrix:
[[175  74]
 [ 78  40]]

=== Feature Importance ===
                Feature     Score
17       Momentum_Decay  0.054776
7        BB_Width_Ratio  0.054083
12           RSI_H4_Raw  0.053408
14        Body_Strength  0.053249
4     Impulse_Convexity  0.052812
5   Range_Expansion_Idx  0.052790
1        Dist_MA_ZScore  0.052698
15      Opening_Gap_ATR  0.051823
13           Wick_Ratio  0.051123
6          RSI_Velocity  0.050517
10         MTF_Trend_H4  0.049929
19             Hour_Cos  0.049882
8             ATR_Shock  0.049744
16        Trend_Fatigue  0.049058
9          Volume_Ratio  0.048959
0           BB_Pos_Norm  0.047977
3         Price_Impulse  0.047582
2        Price_Rank_Win  0.046697
11       Flow_Alignment  0.042588
18             Hour_Sin  0.040306

=== THRESHOLD OPTIMIZATION SCAN ===
Threshold  | Precision (Win%)   | Trades Taken    | Recall    
-----------------------------------------------------------------
> 0.50     | 35.09%           | 114             | 33.90%
> 0.55     | 35.71%           | 56              | 16.95%
> 0.60     | 50.00%           | 36              | 15.25%
> 0.65     | 60.00%           | 20              | 10.17%
> 0.70     | 46.15%           | 13              | 5.08%
> 0.75     | N/A (No Trades)    | 0               | 0.00%
> 0.80     | N/A (No Trades)    | 0               | 0.00%
> 0.85     | N/A (No Trades)    | 0               | 0.00%
> 0.90     | N/A (No Trades)    | 0               | 0.00%
-----------------------------------------------------------------
RECOMMENDATION: Set AI_Threshold to 0.65
Expected Win Rate: 60.00%

Brain saved to experiments/brain_trend_002.json



3. SL=1ATR, TP=1.5ATR Time=36
    status: lab
    id: brain_trend_003
    location: experiments\brain_trend_003.json

Initializing Profile 5 (Trend) Engine...
Loading data from AI_Training_Data.jsonl...
Dataset Shape: (1832, 21)
Class Distribution:
LABEL
0    1130
1     702
Name: count, dtype: int64

Training Trend Model...

=== Profile 5 Trend Performance ===
              precision    recall  f1-score   support

           0       0.66      0.68      0.67       229
           1       0.44      0.42      0.43       138

    accuracy                           0.58       367
   macro avg       0.55      0.55      0.55       367
weighted avg       0.58      0.58      0.58       367

Confusion Matrix:
[[156  73]
 [ 80  58]]

=== Feature Importance ===
                Feature     Score
12           RSI_H4_Raw  0.055426
17       Momentum_Decay  0.054893
1        Dist_MA_ZScore  0.054562
4     Impulse_Convexity  0.054140
0           BB_Pos_Norm  0.053364
15      Opening_Gap_ATR  0.051757
14        Body_Strength  0.051697
8             ATR_Shock  0.051629
10         MTF_Trend_H4  0.050790
5   Range_Expansion_Idx  0.050555
6          RSI_Velocity  0.049741
9          Volume_Ratio  0.049588
7        BB_Width_Ratio  0.049367
16        Trend_Fatigue  0.049044
19             Hour_Cos  0.048174
2        Price_Rank_Win  0.047358
13           Wick_Ratio  0.047022
3         Price_Impulse  0.046819
11       Flow_Alignment  0.044517
18             Hour_Sin  0.039555

=== THRESHOLD OPTIMIZATION SCAN ===
Threshold  | Precision (Win%)   | Trades Taken    | Recall    
-----------------------------------------------------------------
> 0.50     | 44.27%           | 131             | 42.03%
> 0.55     | 44.16%           | 77              | 24.64%
> 0.60     | 54.35%           | 46              | 18.12%
> 0.65     | 53.85%           | 26              | 10.14%
> 0.70     | 60.00%           | 5               | 2.17%
> 0.75     | 100.00%           | 1               | 0.72%
> 0.80     | N/A (No Trades)    | 0               | 0.00%
> 0.85     | N/A (No Trades)    | 0               | 0.00%
> 0.90     | N/A (No Trades)    | 0               | 0.00%
-----------------------------------------------------------------
RECOMMENDATION: Set AI_Threshold to 0.60
Expected Win Rate: 54.35%

Brain saved to experiments/brain_trend_003.json

4. SL=1ATR, TP=2.5ATR Time=60
    status: lab
    id: brain_trend_004
    location: experiments\brain_trend_004.json

(quantbrain) bensonwu@Benson quantbrain % python train_trend_following_engine.py
Initializing Profile 5 (Trend) Engine...
Loading data from AI_Training_Data.jsonl...
Dataset Shape: (1832, 21)
Class Distribution:
LABEL
0    1320
1     512
Name: count, dtype: int64

Training Trend Model...

=== Profile 5 Trend Performance ===
              precision    recall  f1-score   support

           0       0.73      0.79      0.76       268
           1       0.28      0.22      0.25        99

    accuracy                           0.63       367
   macro avg       0.51      0.50      0.50       367
weighted avg       0.61      0.63      0.62       367

Confusion Matrix:
[[211  57]
 [ 77  22]]

=== Feature Importance ===
                Feature     Score
4     Impulse_Convexity  0.057678
1        Dist_MA_ZScore  0.054317
15      Opening_Gap_ATR  0.054158
5   Range_Expansion_Idx  0.054058
17       Momentum_Decay  0.053990
7        BB_Width_Ratio  0.053270
12           RSI_H4_Raw  0.053173
14        Body_Strength  0.053114
9          Volume_Ratio  0.051743
8             ATR_Shock  0.051686
10         MTF_Trend_H4  0.051052
6          RSI_Velocity  0.051001
0           BB_Pos_Norm  0.050246
19             Hour_Cos  0.049184
13           Wick_Ratio  0.049139
3         Price_Impulse  0.048361
2        Price_Rank_Win  0.048229
18             Hour_Sin  0.043997
16        Trend_Fatigue  0.039142
11       Flow_Alignment  0.032461

=== THRESHOLD OPTIMIZATION SCAN ===
Threshold  | Precision (Win%)   | Trades Taken    | Recall    
-----------------------------------------------------------------
> 0.50     | 27.85%           | 79              | 22.22%
> 0.55     | 37.21%           | 43              | 16.16%
> 0.60     | 50.00%           | 22              | 11.11%
> 0.65     | 50.00%           | 8               | 4.04%
> 0.70     | N/A (No Trades)    | 0               | 0.00%
> 0.75     | N/A (No Trades)    | 0               | 0.00%
> 0.80     | N/A (No Trades)    | 0               | 0.00%
> 0.85     | N/A (No Trades)    | 0               | 0.00%
> 0.90     | N/A (No Trades)    | 0               | 0.00%
-----------------------------------------------------------------
RECOMMENDATION: Set AI_Threshold to 0.60
Expected Win Rate: 50.00%

Brain saved to experiments/brain_trend_004.json
