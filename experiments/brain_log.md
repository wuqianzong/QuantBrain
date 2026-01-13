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

2. SL=1ATR, TP=2ATR Time=48
    status: lab
    id: brain_trend_002
    location: experiments\brain_trend_002.json

3. SL=1ATR, TP=1.5ATR Time=36
    status: lab
    id: brain_trend_003
    location: experiments\brain_trend_003.json
